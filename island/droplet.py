"""A liquid clock droplet that splits off the island's side when it opens.

The droplet is its own small popup window. It is drawn as one fill (circle plus
a stretching neck) clipped against the island's exact outline, so it looks like
liquid pulled out of the island even when the island is translucent.
"""
import math
from datetime import datetime
import cairo
import gi
gi.require_version('Gtk','3.0')
gi.require_version('Gdk','3.0')
gi.require_version('PangoCairo','1.0')
from gi.repository import Gtk, Gdk, GLib, Pango, PangoCairo
from .motion import corner_radius, island_region, row_inset

GAP=16          # space between the island and the separated droplet
NECK=10         # how far the neck reaches back into the island (clipped away)
DELAY=0.16      # let the island start opening before the droplet splits off
OPEN=(12.,.5)   # omega, damping ratio: lively, one soft overshoot
CLOSE=(22.,.95) # quick and calm when it is absorbed back


class Spring1:
    def __init__(self): self.x=0.; self.v=0.

    def step(self,target,omega,zeta,dt):
        n=max(1,math.ceil(dt*240)); h=dt/n
        for _ in range(n):
            a=-omega*omega*(self.x-target)-2*zeta*omega*self.v
            self.v+=a*h; self.x+=self.v*h


class Droplet:
    def __init__(self,app):
        self.app=app; self.spring=Spring1(); self.target=0; self.started=0
        self.tick=0; self.last=0; self.clock_timer=0; self.g=None
        self.font=Pango.FontDescription.from_string('Inter Bold')
        self.font.set_absolute_size(14*Pango.SCALE)
        w=self.window=Gtk.Window(type=Gtk.WindowType.POPUP)
        w.set_name('island-droplet'); w.set_app_paintable(True)
        visual=w.get_screen().get_rgba_visual()
        if visual: w.set_visual(visual)
        w.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK|Gdk.EventMask.LEAVE_NOTIFY_MASK|Gdk.EventMask.BUTTON_PRESS_MASK)
        w.connect('draw',self.draw)
        w.connect('enter-notify-event',lambda *_:app.enter())
        w.connect('leave-notify-event',lambda *_:app.schedule_close() or False)
        w.connect('button-press-event',lambda *_:True)
        w.realize()

    def enabled(self):
        return self.app.config['liquid_clock']

    def radius(self):
        layout=self.window.create_pango_layout('00:00'); layout.set_font_description(self.font)
        width,height=layout.get_pixel_size()
        return max(17,(width+20)/2)

    def open(self):
        if not self.enabled(): self.hide(); return
        if self.target==1 and (self.tick or self.window.get_visible()): return
        self.target=1; self.started=GLib.get_monotonic_time()
        if not self.app.config['animations']:
            self.spring.x=1.; self.spring.v=0.; self.place(); self.schedule_clock(); return
        self.run()

    def close(self):
        self.target=0; self.started=GLib.get_monotonic_time()
        if not self.app.config['animations'] or not self.window.get_visible(): self.hide(); return
        self.run()

    def run(self):
        if self.tick: return
        if self.app.window.get_mapped():
            self.last=0; self.tick=self.app.window.add_tick_callback(self.step)
        elif not self.clock_timer:
            # The island may still be mapping; try again on the next frames.
            self.clock_timer=GLib.timeout_add(30,self.retry)

    def retry(self):
        self.clock_timer=0; self.run(); return False

    def hide(self,*_):
        if self.tick: self.app.window.remove_tick_callback(self.tick); self.tick=0
        if self.clock_timer: GLib.source_remove(self.clock_timer); self.clock_timer=0
        self.spring.x=0.; self.spring.v=0.
        self.window.hide()

    def step(self,widget,clock):
        now=clock.get_frame_time()
        dt=min(.05,(now-self.last)/1e6) if self.last else 1/60; self.last=now
        waiting=self.target==1 and GLib.get_monotonic_time()-self.started<DELAY*1e6
        self.spring.step(0 if waiting else self.target,*(OPEN if self.target else CLOSE),dt)
        if not waiting and abs(self.spring.x-self.target)<.002 and abs(self.spring.v)<.02:
            self.spring.x=float(self.target); self.spring.v=0.; self.tick=0
            if self.target: self.place(); self.schedule_clock()
            else: self.hide()
            return False
        self.place()
        return True

    def follow(self):
        """Track the island when it moves or resizes outside a droplet animation."""
        if not self.tick and self.window.get_visible(): self.place()

    def contains(self,x,y):
        if not self.window.get_visible() or not self.g: return False
        g=self.g
        return g['wx']<=x<g['wx']+g['W'] and g['wy']<=y<g['wy']+g['H']

    def place(self):
        app=self.app
        if not app.window.get_visible() or (self.spring.x<.003 and not self.target):
            self.window.hide(); return
        ix,iy,iw,ih=app.visible_bounds()
        R=self.radius(); span=2*R+GAP
        cap_h=getattr(app,'capsule_dimensions',(0,ih))[1] or ih
        # Sit beside the straight part of the side, just below the top corner,
        # where the liquid neck can meet the island cleanly.
        cy=iy+min(ih/2,max(cap_h/2,R+1,corner_radius(iw,ih)))
        inset=row_inset(iw,ih,int(cy-iy))
        # Root the neck where every row it spans is inside the island, so the
        # clipped-off root never peeks out beside the island's rounded corner.
        rows=range(max(0,int(cy-iy-R)),min(ih,int(cy-iy+R)+1))
        root=NECK-(max((row_inset(iw,ih,y) for y in rows),default=inset)-inset)
        W=int(NECK+span*1.3+R*.6+6); H=int(2*R*1.3+6)
        rect=app.window.get_display().get_monitor_at_point(ix+iw//2,iy).get_geometry()
        right=ix+iw-inset
        side=1 if right+span*1.15+R*.3<=rect.x+rect.width else -1
        if side==1: wx=right-NECK
        else: wx=ix+inset+NECK-W
        wy=int(round(cy-H/2))
        island=island_region(iw,ih); island.translate(ix-wx,iy-wy)
        self.g=dict(R=R,span=span,root=root,W=W,H=H,cy=cy-wy,wx=wx,wy=wy,side=side,island=island)
        if self.window.get_size()!=(W,H): self.window.resize(W,H)
        self.window.move(wx,wy)
        self.update_shape()
        if not self.window.get_visible(): self.window.show()
        self.window.queue_draw()

    def color(self):
        c=self.app.config['color']
        return tuple(int(c[i:i+2],16)/255 for i in (1,3,5))+(self.app.config['opacity'],)

    def paint(self,cr,g,rgba):
        """Fill the droplet and its neck once, clipped out of the island's own pixels."""
        cr.save()
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(0,0,g['W'],g['H'])
        for i in range(g['island'].num_rectangles()):
            r=g['island'].get_rectangle(i); cr.rectangle(r.x,r.y,r.width,r.height)
        cr.clip()
        cr.set_fill_rule(cairo.FILL_RULE_WINDING)
        if g['side']<0: cr.translate(g['W'],0); cr.scale(-1,1)
        R=g['R']; e=NECK; y=g['cy']
        cx=e-R+self.spring.x*g['span']
        # Stretch along the motion, keeping the area: reads as liquid, not a sliding disc.
        stretch=min(.22,abs(self.spring.v*g['span'])/2200)
        rx=R*(1+stretch); ry=R/(1+stretch)
        cr.new_path()
        cr.save(); cr.translate(cx,y); cr.scale(rx,ry); cr.arc(0,0,1,0,2*math.pi); cr.restore()
        cr.close_path()
        # Join the neck to the droplet at least a little outside the island, so
        # the emerging droplet gets a smooth fillet instead of a hard corner.
        a=min(math.radians(100),max(math.radians(55),math.acos(max(-1.,min(1.,(cx-e-R*.35)/rx)))))
        jx=cx-rx*math.cos(a); jy=ry*math.sin(a)
        # The neck thins as the droplet pulls away and snaps before it settles.
        k=max(0.,min(1.,(cx-rx-e)/(GAP*.85)))
        if cx>e and jx>e and k<1:
            # Where the droplet still cuts the island's side, the liquid climbs the
            # wall a little above that cut (a meniscus) instead of a hard corner.
            cut=math.sqrt(max(0.,rx*rx-(cx-e)**2))*ry/rx if cx-rx<e else 0.
            he=min(R*1.15,max(R*(.8-.4*k),cut+R*.25 if cut else 0.))
            # Full while merged, pinching to a thread before it snaps.
            waist=max(.8,(he+jy)/2*(1-k)**1.6)
            mx=e+(jx-e)*.5
            b=g['root']
            cr.move_to(min(b,e)-NECK,y-he); cr.line_to(b,y-he)
            cr.curve_to(mx,y-waist,mx,y-waist,jx,y-jy)
            cr.line_to(jx,y+jy)
            cr.curve_to(mx,y+waist,mx,y+waist,b,y+he)
            cr.line_to(min(b,e)-NECK,y+he); cr.close_path()
        cr.set_source_rgba(*rgba); cr.fill()
        cr.restore()
        return cx if g['side']>0 else g['W']-cx

    def update_shape(self):
        g=self.g; gdk=self.window.get_window()
        if not gdk: return
        surface=cairo.ImageSurface(cairo.FORMAT_ARGB32,g['W'],g['H'])
        self.paint(cairo.Context(surface),g,(0,0,0,1))
        region=Gdk.cairo_region_create_from_surface(surface)
        gdk.shape_combine_region(region,0,0); gdk.input_shape_combine_region(region,0,0)

    def draw(self,w,cr):
        cr.set_operator(cairo.OPERATOR_SOURCE); cr.set_source_rgba(0,0,0,0); cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        g=self.g
        if not g: return True
        x=self.paint(cr,g,self.color())
        alpha=max(0.,min(1.,(self.spring.x-.55)/.35))
        if alpha>0:
            layout=PangoCairo.create_layout(cr); layout.set_font_description(self.font)
            layout.set_text(datetime.now().strftime('%H:%M'),-1)
            tw,th=layout.get_pixel_size()
            cr.move_to(x-tw/2,g['cy']-th/2)
            cr.set_source_rgba(.93,.95,1,alpha); PangoCairo.show_layout(cr,layout)
        return True

    def schedule_clock(self):
        if self.clock_timer: GLib.source_remove(self.clock_timer)
        now=datetime.now()
        self.clock_timer=GLib.timeout_add(max(100,round((60-now.second-now.microsecond/1e6)*1000)),self.clock_tick)

    def clock_tick(self):
        self.clock_timer=0
        if self.window.get_visible(): self.window.queue_draw(); self.schedule_clock()
        return False

    def destroy(self):
        self.hide(); self.window.destroy()
