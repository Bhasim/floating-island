"""In-memory notification history and a narrowly scoped, passive D-Bus monitor.

Never owns org.freedesktop.Notifications, reads daemon history, sends alerts,
invokes notification actions, or writes notification data to disk.
"""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
import re
import threading

from gi.repository import Gio, GLib, GObject

NAME = 'org.freedesktop.Notifications'
PATH = '/org/freedesktop/Notifications'
FLAGS = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_data(self, data): self.parts.append(data)
    def handle_starttag(self, tag, attrs):
        if tag in ('br', 'p', 'div'): self.parts.append('\n')


def plain_text(value, limit):
    value = value[:limit * 2]
    parser = PlainText()
    try:
        parser.feed(value); value = ''.join(parser.parts)
    except Exception:
        pass
    return ''.join(c for c in value if c in '\n\t' or ord(c) >= 32)[:limit].strip()


@dataclass
class Notification:
    key: tuple
    app: str
    icon: str
    title: str
    body: str
    received: datetime
    unread: bool = True
    revision: int = 0


class NotificationStore:
    def __init__(self, limit=50):
        self.limit = limit
        self.items = OrderedDict()
        self.revision = 0

    @property
    def unread(self): return sum(item.unread for item in self.items.values())

    def receive(self, key, app, icon, title, body):
        # Only theme icon names: do not read paths, fetch URLs, or decode images.
        icon = icon if re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', icon) else 'application-x-executable-symbolic'
        self.revision += 1
        self.items[key] = Notification(key, plain_text(app, 128) or 'تطبيق', icon,
                                       plain_text(title, 512), plain_text(body, 4096),
                                       datetime.now().astimezone(), revision=self.revision)
        self.items.move_to_end(key, last=False)
        while len(self.items) > self.limit: self.items.popitem(last=True)

    def read(self, key=None):
        for item in self.items.values():
            if key is None or item.key == key: item.unread = False

    def remove(self, key): self.items.pop(key, None)
    def clear(self): self.items.clear()


class Notifications(GObject.Object):
    __gsignals__ = {'changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, enabled=True, bus_address=None):
        super().__init__()
        self.store = NotificationStore()
        self.enabled = False
        self.available = False
        self.error = ''
        self.address = bus_address
        self.control = None
        self.monitor = None
        self.watch = 0
        self.retry = 0
        self.epoch = 0
        self.token = 0
        self.owner = None
        if enabled: self.set_enabled(True)

    def changed(self): self.emit('changed')

    def set_enabled(self, enabled):
        if self.enabled == enabled: return
        self.enabled = enabled
        self.epoch += 1
        self._stop_monitor()
        if self.retry: GLib.source_remove(self.retry); self.retry = 0
        if self.watch: Gio.bus_unwatch_name(self.watch); self.watch = 0
        if self.control:
            self.control.close(None, None, None); self.control = None
        self.store.clear()
        self.available = False
        self.owner = None
        self.error = ''
        self.changed()
        if enabled: self._start_control()

    def _start_control(self):
        epoch = self.epoch
        def work():
            conn = None
            try:
                address = self.address or Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
                conn = Gio.DBusConnection.new_for_address_sync(address, FLAGS, None, None)
                conn.set_exit_on_close(False)
            except GLib.Error:
                pass
            GLib.idle_add(self._control_ready, conn, epoch)
        threading.Thread(target=work, daemon=True).start()

    def _control_ready(self, conn, epoch):
        if epoch != self.epoch or not self.enabled:
            if conn: conn.close(None, None, None)
            return False
        if not conn:
            self.error = 'اتصال جلسة D-Bus غير متاح؛ ستتم إعادة المحاولة.'
            self.changed(); self._schedule_retry(self._start_control)
            return False
        self.control = conn
        conn.connect('closed', lambda *_: GLib.idle_add(self._control_lost, epoch))
        self.watch = Gio.bus_watch_name_on_connection(conn, NAME, Gio.BusNameWatcherFlags.NONE,
                                                      self._appeared, self._vanished)
        return False

    def _control_lost(self, epoch):
        if epoch != self.epoch or not self.enabled: return False
        if self.watch: Gio.bus_unwatch_name(self.watch); self.watch = 0
        self.control = None; self.owner = None
        self._stop_monitor()
        self.error = 'انقطع اتصال جلسة الإشعارات؛ ستتم إعادة المحاولة.'
        self.changed(); self._schedule_retry(self._start_control)
        return False

    def _appeared(self, conn, name, owner):
        if not self.enabled: return
        self.owner = owner
        if self.retry: GLib.source_remove(self.retry); self.retry = 0
        self._start_monitor()

    def _vanished(self, conn, name):
        if not self.enabled: return
        self.owner = None
        self._stop_monitor()
        self.error = 'خدمة إشعارات النظام غير متاحة حاليًا.'
        self.changed()

    def _schedule_retry(self, callback):
        if self.retry or not self.enabled: return
        def retry():
            self.retry = 0
            if self.enabled: callback()
            return False
        self.retry = GLib.timeout_add_seconds(30, retry)

    def _stop_monitor(self):
        self.token += 1
        self.available = False
        if self.monitor:
            conn, filter_id = self.monitor
            self.monitor = None
            conn.remove_filter(filter_id)
            conn.close(None, None, None)

    def _start_monitor(self):
        if not self.enabled or not self.owner: return
        self._stop_monitor()
        token, owner = self.token, self.owner
        self.error = ''
        self.changed()
        def work():
            conn, filter_id = None, None
            try:
                address = self.address or Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
                conn = Gio.DBusConnection.new_for_address_sync(address, FLAGS, None, None)
                conn.set_exit_on_close(False)
                pending = OrderedDict()
                def message_filter(connection, message, incoming, *unused):
                    if not incoming: return message
                    kind = message.get_message_type()
                    if kind == Gio.DBusMessageType.METHOD_CALL:
                        # Consume monitored calls: GDBus must NOT auto-reply on a monitor.
                        if (message.get_interface() == NAME and message.get_member() == 'Notify'
                                and message.get_path() == PATH and message.get_destination() in (NAME, owner)):
                            body = message.get_body()
                            if body and body.get_type_string() == '(susssasa{sv}i)':
                                hints = body.get_child_value(6)
                                transient = hints.lookup_value('transient', GLib.VariantType.new('b'))
                                if not transient or not transient.get_boolean():
                                    fields = tuple(body.get_child_value(i).get_string()[:limit]
                                                   for i, limit in ((0,256),(2,256),(3,1024),(4,8192)))
                                    pending[(message.get_sender(), message.get_serial())] = fields
                                    while len(pending) > 100: pending.popitem(last=False)
                        return None
                    if message.get_sender() == owner and kind in (Gio.DBusMessageType.METHOD_RETURN, Gio.DBusMessageType.ERROR):
                        fields = pending.pop((message.get_destination(), message.get_reply_serial()), None)
                        body = message.get_body()
                        if fields and kind == Gio.DBusMessageType.METHOD_RETURN and body and body.get_type_string() == '(u)':
                            identifier = body.get_child_value(0).get_uint32()
                            GLib.idle_add(self._received, token, identifier, fields)
                        return None
                    return message  # Includes the reply to BecomeMonitor itself.
                filter_id = conn.add_filter(message_filter, None)
                rules = ["type='method_call',interface='org.freedesktop.Notifications',member='Notify',path='/org/freedesktop/Notifications'",
                         f"type='method_return',sender='{owner}'", f"type='error',sender='{owner}'"]
                conn.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                               'org.freedesktop.DBus.Monitoring', 'BecomeMonitor',
                               GLib.Variant('(asu)', (rules, 0)), None,
                               Gio.DBusCallFlags.NONE, 3000, None)
            except GLib.Error:
                if conn:
                    if filter_id is not None: conn.remove_filter(filter_id)
                    conn.close(None, None, None)
                conn = None
            GLib.idle_add(self._monitor_ready, conn, filter_id, token)
        threading.Thread(target=work, daemon=True).start()

    def _monitor_ready(self, conn, filter_id, token):
        if token != self.token or not self.enabled:
            if conn:
                conn.remove_filter(filter_id); conn.close(None, None, None)
            return False
        if not conn:
            self.error = 'تعذّر استقبال الإشعارات: قد لا تسمح الجلسة بمراقبة D-Bus. لم تُغيّر خدمة النظام.'
            self.changed(); self._schedule_retry(self._start_monitor)
            return False
        self.monitor = conn, filter_id
        conn.connect('closed', lambda *_: GLib.idle_add(self._monitor_lost, token))
        self.available = True
        self.error = ''
        self.changed()
        return False

    def _monitor_lost(self, token):
        if token != self.token or not self.enabled: return False
        self._stop_monitor()
        self.error = 'انقطع استقبال الإشعارات؛ ستتم إعادة المحاولة.'
        self.changed(); self._schedule_retry(self._start_monitor)
        return False

    def _received(self, token, identifier, fields):
        if token != self.token or not self.enabled: return False
        app, icon, title, body = fields
        self.store.receive((token, identifier), app, icon, title, body)
        self.changed()
        return False

    def mark_read(self, key=None): self.store.read(key); self.changed()
    def remove(self, key): self.store.remove(key); self.changed()
    def clear(self): self.store.clear(); self.changed()
    def close(self): self.set_enabled(False)
