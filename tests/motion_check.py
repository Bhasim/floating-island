"""Native GTK motion checks, with no user data or settings saved."""
import sys,time
import ctypes as C
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from island.app import Island
from island.motion import Spring
from gi.repository import Gtk, GdkX11

def spin(seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        while Gtk.events_pending(): Gtk.main_iteration_do(False)
        time.sleep(.003)

app=Island(); app.set_application_id('io.github.floatingisland.MotionTest')
app.config.data.update(width=520,height=642,animations=True,auto_hide=False,notifications_enabled=False,weather_location='')
app.config.data['global_shortcut']=False;app.config.data['hover_open']=True;app.register(None);app.activate();app.windows.items=lambda *_:[]
app.desktop_folder=None;app.refresh_desktop()
if app.desktop_monitor: app.desktop_monitor.cancel()
events=[]
app.window.connect('configure-event',lambda w,e:events.append((e.x,e.y,e.width,e.height)) or False)
app.hold();app.expand(False);spin(.7)
closed=app.visible_bounds()[2:];print('closed',closed)
events.clear()
app.expand(True)
samples=[]
font_samples=[]
for _ in range(35):
    spin(.02);samples.append(app.visible_bounds()[2:])
    if app.panel.get_opacity()>.1:
        font_samples.append((app.layout_scale,app.clock_label.get_style_context().get_font(Gtk.StateFlags.NORMAL).get_size()))
print('open samples',samples)
print('Native configure events during opening:',len(events),flush=True)
assert len(set(font_samples))==1,'visible panel font remains fixed through opening and settling'
assert len(set(samples))>8,'multiple visible island sizes'
assert not events,'no native move/resize requests during opening'
assert abs(samples[-1][0]-520)<=2 and abs(samples[-1][1]-642)<=2,'settle at configured size'
assert any(closed[1]+10<h<620 for w,h in samples),'height smoothly grows'
assert any(closed[0]<w<518 for w,h in samples),'width smoothly grows'
settled_scale=app.layout_scale
for _ in range(4): app.layout_panel(); spin(.08)
assert app.layout_scale==settled_scale,'repeated layout updates preserve fitted font size'
capsule_font=app.summary.get_style_context().get_font(Gtk.StateFlags.NORMAL).get_size()
events.clear()
app.busy=0;app.expand(False);spin(.12)
before=app.visible_bounds()[2:];app.expand(True);spin(.02);after=app.visible_bounds()[2:]
assert abs(after[1]-before[1])<120,'reversal continues from current geometry'
spin(.8);assert app.expanded and not app.motion_tick,'reverse settles open'
app.expand(False);spin(.8)
assert abs(app.visible_bounds()[3]-closed[1])<=2,'closed capsule restored'
assert not events,'no native move/resize requests during closing or reversal'
assert app.summary.get_style_context().get_font(Gtk.StateFlags.NORMAL).get_size()==capsule_font,'capsule font stable when closed'
assert app.layout_scale==settled_scale,'closing and reopening preserve panel font size'
assert not app.motion_tick and app.motion_spring is None,'no animation ticks at rest'
# Query the X11 server's actual input shape, not just the Python geometry.
class Rect(C.Structure):
    _fields_=[('x',C.c_short),('y',C.c_short),('width',C.c_ushort),('height',C.c_ushort)]
x=C.CDLL('libX11.so.6'); ext=C.CDLL('libXext.so.6')
x.XOpenDisplay.restype=C.c_void_p; display=x.XOpenDisplay(None)
ext.XShapeGetRectangles.argtypes=[C.c_void_p,C.c_ulong,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_int)]
ext.XShapeGetRectangles.restype=C.POINTER(Rect)
x.XFree.argtypes=[C.c_void_p];x.XCloseDisplay.argtypes=[C.c_void_p]
count=C.c_int();ordering=C.c_int()
rects=ext.XShapeGetRectangles(display,app.window.get_window().get_xid(),2,C.byref(count),C.byref(ordering))
assert count.value>0
assert max(rects[i].y+rects[i].height for i in range(count.value))<=closed[1], 'invisible canvas excluded from actual X11 input shape'
x.XFree(rects);x.XCloseDisplay(display)

app.config.data['auto_hide']=True
app.expand(True);spin(.7)
app.expand(False);spin(.8)
assert app.auto_hidden and not app.window.get_visible() and not app.motion_tick,'auto-hide waits for closing motion'
app.config.data['auto_hide']=False
app.config.data['animations']=False;app.expand(True);spin(.2)
assert not app.motion_tick and app.window.get_size().height>=640,'disabled motion immediate'
app.shutdown_app()
s=Spring(300,40);s.target=[520,642]
for _ in range(120):s.step(1/60)
assert s.value==s.target
print('PASS native morph sizes, reversal, settling, idle cleanup, disabled motion')
