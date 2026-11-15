"""Native pointer and global hotkey checks against synthetic browser tab controls."""
import ctypes as C
from pathlib import Path
import sys,time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from island.app import Island
from island.hotkey import Hotkey
from gi.repository import Gtk,Gdk

def spin(seconds=.3):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        while Gtk.events_pending(): Gtk.main_iteration_do(False)
        time.sleep(.004)

x=C.CDLL('libX11.so.6');xt=C.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=C.c_void_p;d=x.XOpenDisplay(None)
x.XFlush.argtypes=[C.c_void_p]
x.XKeysymToKeycode.argtypes=[C.c_void_p,C.c_ulong];x.XKeysymToKeycode.restype=C.c_uint
xt.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
xt.XTestFakeButtonEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
xt.XTestFakeKeyEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
def move(px,py):
    xt.XTestFakeMotionEvent(d,-1,px,py,0);x.XFlush(d);spin()
def click():
    xt.XTestFakeButtonEvent(d,1,1,0);xt.XTestFakeButtonEvent(d,1,0,0);x.XFlush(d);spin()
def shortcut():
    codes=[x.XKeysymToKeycode(d,k) for k in [0xffe3,0xffe9,ord('i')]]
    for code in codes: xt.XTestFakeKeyEvent(d,code,1,0)
    for code in reversed(codes): xt.XTestFakeKeyEvent(d,code,0,0)
    x.XFlush(d);spin(.7)

app=Island();app.set_application_id('io.github.floatingisland.BrowserTest')
app.config.data.update(animations=True,auto_hide=True,hover_open=False,global_shortcut=True,notifications_enabled=False,weather_location='',width=520,height=642)
app.register(None);app.activate();spin(.7)
try:
    assert app.hotkey.display and not app.hotkey.error,'global shortcut registered'
    duplicate=Hotkey(lambda:None)
    assert duplicate.error and duplicate.display is None,'occupied shortcut fails without stealing or crashing'
    move(5,700);app.expand(False);spin(1)
    assert app.auto_hidden,'auto-hide enabled'
    wx,wy,w,h=app.hide_zone
    browser=Gtk.Window(title='Synthetic browser tab buttons');browser.set_decorated(False)
    browser.move(wx,8);browser.set_default_size(w,36)
    controls=Gtk.Box();browser.add(controls);hits=[]
    for text in ['+','×']:
        b=Gtk.Button(label=text);b.connect('clicked',lambda b:hits.append(b.get_label()));controls.pack_start(b,True,True,0)
    browser.show_all();spin()
    for b in controls.get_children():
        bx,by=browser.get_position();point=b.translate_coordinates(browser,0,0);a=b.get_allocation()
        move(bx+point[0]+a.width//2,by+point[1]+a.height//2);click()
        assert app.auto_hidden and not app.expanded,'tab controls do not reveal or expand island'
    assert hits==['+','×'],'both underlying browser controls receive actual clicks'
    move(wx+w//2,0);spin(.6)
    assert not app.auto_hidden and not app.expanded,'edge shows only capsule'
    spin(1.2);assert not app.auto_hidden and not app.expanded,'capsule stays stable while pointer rests on top edge'
    move(5,700);spin(1.1);assert app.auto_hidden,'retreating from edge hides capsule without a native leave event'
    move(wx+w//2,0);spin(.4)
    bx,by,bw,bh=app.visible_bounds();move(bx+bw//2,by+bh//2);spin(.8)
    assert not app.expanded,'hover on visible capsule does not open panel'
    coords=app.dot.translate_coordinates(app.window,0,0);a=app.dot.get_allocation();winx,winy=app.window.get_position()
    move(winx+coords[0]+a.width//2,winy+coords[1]+a.height//2);click();spin(.6)
    assert app.expanded,'actual click opens panel'
    move(5,700);spin(1.5)
    assert app.auto_hidden and not app.expanded,'leaving closes and hides'
    shortcut();assert app.expanded and not app.auto_hidden,'global shortcut opens hidden island'
    shortcut();assert app.auto_hidden and not app.window.get_visible(),'global shortcut hides visible island'
    app.config.data['hover_open']=True
    move(wx+w//2,0);spin(.8)
    # Move inside the capsule to intentionally exercise the opt-in old behavior.
    bx,by,bw,bh=app.visible_bounds();move(bx+bw//2,by+bh//2);spin(.5)
    assert app.expanded,'optional hover mode remains available'
    browser.destroy()
finally:
    app.shutdown_app()
replacement=Hotkey(lambda:None)
assert replacement.display and not replacement.error,'shortcut released on shutdown'
replacement.close()
print('PASS browser plus/close clicks, top-edge capsule, click-to-open, auto-hide, actual global shortcut, conflict cleanup, optional hover')
