import subprocess
import time
import unittest
from gi.repository import Gio, GLib
from island.notifications import NotificationStore, Notifications, FLAGS, NAME, PATH


def wait_for(predicate, seconds=4):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        for _ in range(200):
            if not GLib.MainContext.default().pending(): break
            GLib.MainContext.default().iteration(False)
        if predicate(): return
        time.sleep(.005)
    raise AssertionError('Timed out waiting for notification state')


class StoreTests(unittest.TestCase):
    def test_bound_updates_read_and_clear(self):
        store=NotificationStore()
        for number in range(60): store.receive((1,number),'Test','dialog-information','Title','Body')
        self.assertEqual(len(store.items),50); self.assertEqual(store.unread,50)
        store.read((1,59)); self.assertEqual(store.unread,49)
        store.receive((1,59),'Test','dialog-information','Updated','New body')
        self.assertEqual(len(store.items),50); self.assertEqual(store.unread,50)
        self.assertEqual(next(iter(store.items)),(1,59))
        store.read(); self.assertEqual(store.unread,0)
        store.remove((1,59)); self.assertEqual(len(store.items),49)
        store.clear(); self.assertEqual(len(store.items),0)

    def test_plain_text_bounded_payload_and_icon_safety(self):
        store=NotificationStore()
        store.receive((1,1),'Demo','https://example.invalid/private.png','<b>عنوان</b>','<a href="https://example.invalid">نص</a>\x00'+'a'*10000)
        item=next(iter(store.items.values()))
        self.assertEqual(item.title,'عنوان'); self.assertTrue(item.body.startswith('نص'))
        self.assertNotIn('\x00',item.body); self.assertLessEqual(len(item.body),4096)
        self.assertEqual(item.icon,'application-x-executable-symbolic')


XML='''<node><interface name="org.freedesktop.Notifications"><method name="Notify">
<arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
<arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/>
<arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/>
</method></interface></node>'''


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.daemon=subprocess.Popen(['dbus-daemon','--session','--nofork','--print-address=1'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        self.address=self.daemon.stdout.readline().strip()
        self.connections=[]; self.calls=0; self.next_id=1
        self.server=self.connection(); self.register_server(self.server)
        self.client=self.connection()
        self.notifications=Notifications(bus_address=self.address)
        wait_for(lambda:self.notifications.available or bool(self.notifications.error))
        self.assertTrue(self.notifications.available,self.notifications.error)

    def connection(self):
        conn=Gio.DBusConnection.new_for_address_sync(self.address,FLAGS,None,None)
        conn.set_exit_on_close(False); self.connections.append(conn); return conn

    def register_server(self,conn):
        def method(connection,sender,path,interface,name,parameters,invocation):
            self.calls+=1
            app,replace,*_=parameters.unpack()
            if app=='Rejected':
                invocation.return_dbus_error('org.freedesktop.DBus.Error.InvalidArgs','Synthetic rejection')
                return
            identifier=replace or self.next_id
            if not replace: self.next_id+=1
            invocation.return_value(GLib.Variant('(u)',(identifier,)))
        conn.register_object(PATH,Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0],method,None,None)
        conn.call_sync('org.freedesktop.DBus','/org/freedesktop/DBus','org.freedesktop.DBus','RequestName',GLib.Variant('(su)',(NAME,0)),None,Gio.DBusCallFlags.NONE,2000,None)

    def send(self,app='Demo',replace=0,title='Synthetic private title',body='Synthetic private body',transient=False):
        results=[]
        def done(conn,result):
            try: results.append(conn.call_finish(result).unpack()[0])
            except GLib.Error: results.append(None)
        hints={'transient':GLib.Variant('b',True)} if transient else {}
        self.client.call(NAME,PATH,NAME,'Notify',GLib.Variant('(susssasa{sv}i)',(app,replace,'dialog-information',title,body,[],hints,1500)),None,Gio.DBusCallFlags.NONE,2000,None,done)
        wait_for(lambda:bool(results))
        # The monitor's processing happens on a separate connection.
        end=time.monotonic()+.10
        while time.monotonic()<end:
            while GLib.MainContext.default().pending(): GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        return results[0]

    def tearDown(self):
        if hasattr(self,'notifications'): self.notifications.close()
        for conn in self.connections:
            if not conn.is_closed(): conn.close_sync(None)
        self.daemon.terminate(); self.daemon.wait(timeout=3); self.daemon.stdout.close()
        for _ in range(30):
            if not GLib.MainContext.default().pending(): break
            GLib.MainContext.default().iteration(False)

    def test_passive_capture_replace_and_no_server_mutation(self):
        owner=self.server.get_unique_name()
        identifier=self.send()
        self.assertEqual(self.calls,1); self.assertEqual(self.notifications.store.unread,1)
        self.assertEqual(self.client.call_sync('org.freedesktop.DBus','/org/freedesktop/DBus','org.freedesktop.DBus','GetNameOwner',GLib.Variant('(s)',(NAME,)),None,Gio.DBusCallFlags.NONE,2000,None).unpack()[0],owner)
        self.notifications.mark_read(); self.assertEqual(self.notifications.store.unread,0)
        self.send(replace=identifier,body='Updated synthetic body')
        self.assertEqual(self.calls,2); self.assertEqual(len(self.notifications.store.items),1)
        self.assertEqual(self.notifications.store.unread,1)
        self.assertEqual(next(iter(self.notifications.store.items.values())).body,'Updated synthetic body')
        self.notifications.clear(); self.assertEqual(self.calls,2); self.assertFalse(self.notifications.store.items)

    def test_transient_and_rejected_notifications_not_archived(self):
        self.send(transient=True); self.send(app='Rejected')
        self.assertEqual(self.calls,2); self.assertFalse(self.notifications.store.items)

    def test_disable_clears_memory_and_does_not_collect_backlog(self):
        self.send(); self.notifications.set_enabled(False)
        self.assertFalse(self.notifications.store.items)
        self.send(); self.assertFalse(self.notifications.store.items)
        self.notifications.set_enabled(True); wait_for(lambda:self.notifications.available)
        self.assertFalse(self.notifications.store.items)
        self.send(); self.assertEqual(len(self.notifications.store.items),1)

    def test_daemon_restart_keeps_history_and_uses_new_identity(self):
        self.send(); self.server.close_sync(None)
        wait_for(lambda:not self.notifications.available)
        self.server=self.connection(); self.next_id=1; self.register_server(self.server)
        wait_for(lambda:self.notifications.available)
        self.send()
        self.assertEqual(len(self.notifications.store.items),2)
