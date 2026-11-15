"""Clipped GTK content and a critically damped spring for island geometry."""
import math
import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk, Gdk


class Spring:
    def __init__(self, width, height):
        self.value=[float(width),float(height)]
        self.velocity=[0.,0.]
        self.target=self.value.copy()

    def step(self, dt):
        # Exact critically damped solution: stable after dropped frames, no overshoot.
        omega=24.
        decay=math.exp(-omega*dt)
        for i in range(2):
            delta=self.value[i]-self.target[i]
            c=self.velocity[i]+omega*delta
            self.value[i]=self.target[i]+(delta+c*dt)*decay
            self.velocity[i]=(self.velocity[i]-omega*c*dt)*decay
        done=all(abs(self.value[i]-self.target[i])<.3 and abs(self.velocity[i])<4 for i in range(2))
        if done: self.value=self.target.copy(); self.velocity=[0.,0.]
        return done


class MorphFrame(Gtk.Bin):
    """Keep content laid out at full size while the native window morphs around it."""
    def __init__(self):
        super().__init__()
        self.geometry=None
        self.content=None
        self.visual=None

    def do_get_preferred_width(self):
        if self.geometry: return self.geometry[0],self.geometry[0]
        return self.get_child().get_preferred_width()

    def do_get_preferred_height(self):
        if self.geometry: return self.geometry[1],self.geometry[1]
        return self.get_child().get_preferred_height()

    def do_get_preferred_height_for_width(self,width):
        if self.geometry: return self.geometry[1],self.geometry[1]
        return self.get_child().get_preferred_height_for_width(width)

    def do_size_allocate(self, allocation):
        self.set_allocation(allocation)
        child=self.get_child()
        if child and child.get_visible():
            width,height=self.content or (allocation.width,allocation.height)
            rect=Gdk.Rectangle()
            rect.x=allocation.x+(allocation.width-width)//2; rect.y=allocation.y
            rect.width=width; rect.height=height
            child.size_allocate(rect)

    def do_draw(self, cr):
        cr.save()
        width,height=self.visual or (self.get_allocated_width(),self.get_allocated_height())
        cr.rectangle((self.get_allocated_width()-width)//2,0,width,height); cr.clip()
        result=Gtk.Bin.do_draw(self,cr)
        cr.restore()
        return result
