"""GTK privacy and notification controls with synthetic data only.

The monitor backend is independently exercised on a private real D-Bus bus by
 test_notifications.py. No desktop notifications, network changes or location
requests are sent by this UI check. Account settings are never saved.
"""
import ctypes as C
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch, PropertyMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from island.app import Island
from island.notifications import Notifications
from gi.repository import Gtk,Gdk

class FixtureNotifications(Notifications):
    def _start_control(self): self.available=True; self.changed()

with patch('island.app.Notifications',FixtureNotifications):
    app=Island()
    app.config.data.update(weather_location='',width=520,height=642,color='#171b26',opacity=1.0,animations=False,notification_private=True,notifications_enabled=True)
    app.config.data['auto_hide']=False; app.config.data['global_shortcut']=False; app.config.data['hover_open']=True; app.register(None); app.activate()
app.desktop_folder=None; app.refresh_desktop()
if app.desktop_monitor: app.desktop_monitor.cancel()

network=patch.object(type(app.network),'label',new_callable=PropertyMock,return_value='شبكة تجريبية');network.start()
app.windows.items=lambda *_:[];app.window_changed()

def spin(seconds=.3):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        for _ in range(200):
            if not Gtk.events_pending(): break
            Gtk.main_iteration_do(False)
        time.sleep(.005)

results=[]
def check(value,name):
    results.append({'test':name,'passed':bool(value)})
    print(('PASS ' if value else 'FAIL ')+name,flush=True)

def receive(identifier,title='عنوان تجريبي خاص',body='نص رسالة تجريبية لا يخص أي حساب حقيقي'):
    app.notifications._received(app.notifications.token,identifier,('برنامج تجريبي','mail-unread-symbolic',title,body))
    spin(.15)

x=C.CDLL('libX11.so.6');xt=C.CDLL('libXtst.so.6')
x.XOpenDisplay.argtypes=[C.c_char_p];x.XOpenDisplay.restype=C.c_void_p;display=x.XOpenDisplay(None)
x.XFlush.argtypes=[C.c_void_p]
xt.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
xt.XTestFakeButtonEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
def click(widget):
    coords=widget.translate_coordinates(app.window,0,0)
    wx,wy=app.window.get_position();a=widget.get_allocation()
    xt.XTestFakeMotionEvent(display,-1,wx+coords[0]+a.width//2,wy+coords[1]+a.height//2,0)
    x.XFlush(display);spin(.08)
    xt.XTestFakeButtonEvent(display,1,True,0);xt.XTestFakeButtonEvent(display,1,False,0);x.XFlush(display);spin(.25)

spin(.6)
xt.XTestFakeMotionEvent(display,-1,10,790,0);x.XFlush(display)
app.expand(False);spin(.6)
check(not app.notification_badge.get_visible(),'Zero unread hides capsule badge')
active_before=app.windows.screen.get_active_window()
receive(1)
check(app.notification_badge.get_visible() and app.notification_badge.get_label()=='1','New notification shows capsule counter')
check(not app.expanded and app.windows.screen.get_active_window()==active_before,'Receiving notification does not open panel or steal focus')
app.hold();click(app.notification_badge);spin(.5)
key=next(iter(app.notifications.store.items))
widgets=app.notification_widgets[key]
check(widgets['title'].get_text()=='محتوى الإشعار مخفي' and widgets['body'].get_text()=='','Default privacy removes title and body from GTK labels')
check(app.notifications.store.unread==1,'Opening panel does not mark notification read')
click(widgets['reveal'])
widgets=app.notification_widgets[key]
check(widgets['title'].get_text()=='عنوان تجريبي خاص' and bool(widgets['body'].get_text()),'Actual mouse click explicitly reveals notification')
check(app.notifications.store.unread==1,'Reveal does not mark notification read')
receive(1,body='تحديث تجريبي يجب إخفاؤه')
check(app.notification_widgets[key]['body'].get_text()=='','Replacement hides newly updated private content again')
app.release();xt.XTestFakeMotionEvent(display,-1,10,790,0);x.XFlush(display)
app.expand(False);spin(.5);app.expand(True);app.hold();spin(.5)
check(app.notification_widgets[key]['body'].get_text()=='','Closing panel hides previously revealed content again')
app.notification_widgets[key]['read'].emit('clicked');spin()
check(not app.notification_badge.get_visible() and len(app.notifications.store.items)==1,'Mark read hides counter but keeps history')
receive(1,body='تحديث تجريبي')
check(app.notifications.store.unread==1 and len(app.notifications.store.items)==1,'Replacement updates row and resets unread')
receive(2,title='تنزيل تجريبي',body='اكتمل تنزيل مثال')
check(app.notification_badge.get_label()=='2','Counter shows unread items rather than all history')
Path('dist').mkdir(exist_ok=True)
wx,wy=app.window.get_position();w,h=app.window.get_size()
Gdk.pixbuf_get_from_window(Gdk.get_default_root_window(),wx,wy,w,h).savev('dist/notifications-preview.png','png',[],[])
app.notifications_read_all.emit('clicked');spin()
check(app.notifications.store.unread==0 and len(app.notifications.store.items)==2,'Read all preserves history')
app.notification_widgets[key]['erase'].emit('clicked');spin()
check(len(app.notifications.store.items)==1,'Remove deletes only selected local row')
app.notifications_clear_all.emit('clicked');spin()
check(not app.notifications.store.items and not app.notification_badge.get_visible(),'Clear all removes local history and counter')
receive(3)
with tempfile.TemporaryDirectory() as directory:
    app.config.path=Path(directory)/'config.json'
    app.settings();spin()
    check('notification_private' in app.settings_fields and 'notifications_enabled' in app.settings_fields,'Privacy and reception controls exist in real settings')
    app.settings_fields['notification_private'].set_active(False)
    app.settings_window.response(Gtk.ResponseType.OK);spin()
    key=next(iter(app.notifications.store.items))
    check(app.notification_widgets[key]['title'].get_text()=='عنوان تجريبي خاص','Saving privacy preference can reveal content by choice')
    app.settings();spin();app.settings_fields['notifications_enabled'].set_active(False)
    app.settings_window.response(Gtk.ResponseType.OK);spin()
    check(not app.notifications.store.items and not app.notification_section.get_visible(),'Disabling reception clears memory and hides section')
    app.settings();spin();app.settings_fields['notifications_enabled'].set_active(True)
    app.settings_fields['notification_private'].set_active(True)
    app.settings_window.response(Gtk.ResponseType.OK);spin()
    check(app.notifications.available and not app.notifications.store.items,'Re-enabling reception starts with empty history')
app.notifications.error='استقبال الإشعارات غير متاح للاختبار';app.notifications.available=False;app.notifications.changed();spin()
check(app.notification_badge.get_label()=='!' and bool(app.notification_status.get_text()),'Unavailable monitor is explicit, not a false zero')
app.notifications.error='';app.notifications.available=True;app.notifications.changed()
for width,height in [(320,340),(520,642),(800,740)]:
    app.config.data.update(width=width,height=height)
    receive(width);app.expand(True);spin(.7)
    actual=app.window.get_size()
    print('Measured notification panel:',width,height,tuple(actual),flush=True)
    check(abs(actual.width-width)<=2 and abs(actual.height-height)<=2,f'Notifications fit expanded {width}x{height}')
Path('dist/notification-ui-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
active_before=None
app.shutdown_app();network.stop()
assert all(r['passed'] for r in results)
