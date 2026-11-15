"""Session-only X11 shortcut; never edits desktop keybindings."""
import ctypes as C
import ctypes.util
from gi.repository import GLib


class KeyEvent(C.Structure):
    _fields_=[('type',C.c_int),('serial',C.c_ulong),('send_event',C.c_int),
              ('display',C.c_void_p),('window',C.c_ulong),('root',C.c_ulong),
              ('subwindow',C.c_ulong),('time',C.c_ulong),('x',C.c_int),('y',C.c_int),
              ('x_root',C.c_int),('y_root',C.c_int),('state',C.c_uint),
              ('keycode',C.c_uint),('same_screen',C.c_int)]


class Hotkey:
    def __init__(self,callback):
        self.callback=callback; self.watch=0; self.display=None; self.error=''; self.held=False
        self.x=C.CDLL(ctypes.util.find_library('X11'))
        signatures={'XOpenDisplay':([C.c_char_p],C.c_void_p),
                    'XDefaultRootWindow':([C.c_void_p],C.c_ulong),
                    'XKeysymToKeycode':([C.c_void_p,C.c_ulong],C.c_uint),
                    'XGrabKey':([C.c_void_p,C.c_int,C.c_uint,C.c_ulong,C.c_int,C.c_int,C.c_int],C.c_int),
                    'XUngrabKey':([C.c_void_p,C.c_int,C.c_uint,C.c_ulong],C.c_int),
                    'XSync':([C.c_void_p,C.c_int],C.c_int),
                    'XSetErrorHandler':([C.c_void_p],C.c_void_p),
                    'XPending':([C.c_void_p],C.c_int),
                    'XNextEvent':([C.c_void_p,C.c_void_p],C.c_int),
                    'XConnectionNumber':([C.c_void_p],C.c_int),
                    'XCloseDisplay':([C.c_void_p],C.c_int),
                    'XkbSetDetectableAutoRepeat':([C.c_void_p,C.c_int,C.POINTER(C.c_int)],C.c_int)}
        for name,(args,result) in signatures.items():
            function=getattr(self.x,name);function.argtypes=args;function.restype=result
        self.display=self.x.XOpenDisplay(None)
        if not self.display: self.error='اختصار لوحة المفاتيح يتطلب X11'; return
        self.root=self.x.XDefaultRootWindow(self.display)
        self.code=self.x.XKeysymToKeycode(self.display,ord('i'))
        self.modifiers=[12,14,28,30]  # Ctrl+Alt with CapsLock / NumLock variants.
        errors=[]
        handler_type=C.CFUNCTYPE(C.c_int,C.c_void_p,C.c_void_p)
        def on_error(display,event):
            if display==self.display: errors.append(True); return 0
            return handler_type(previous)(display,event) if previous else 0
        handler=handler_type(on_error)
        previous=self.x.XSetErrorHandler(C.cast(handler,C.c_void_p))
        try:
            for modifiers in self.modifiers:
                self.x.XGrabKey(self.display,self.code,modifiers,self.root,False,1,1)
            self.x.XSync(self.display,False)
        finally: self.x.XSetErrorHandler(previous)
        if errors or not self.code:
            self.error='تعذر حجز Ctrl+Alt+I؛ قد يكون مستخدمًا في برنامج آخر'
            self.close(); return
        supported=C.c_int()
        self.x.XkbSetDetectableAutoRepeat(self.display,True,C.byref(supported))
        self.watch=GLib.io_add_watch(self.x.XConnectionNumber(self.display),GLib.IO_IN,self.events)

    def events(self,*_):
        event=C.create_string_buffer(192)
        while self.display and self.x.XPending(self.display):
            self.x.XNextEvent(self.display,event)
            key=KeyEvent.from_buffer(event)
            if key.type==2 and not self.held:
                self.held=True; self.callback()
            elif key.type==3: self.held=False
        return True

    def close(self):
        if self.watch: GLib.source_remove(self.watch); self.watch=0
        if self.display:
            for modifiers in self.modifiers:
                self.x.XUngrabKey(self.display,self.code,modifiers,self.root)
            self.x.XSync(self.display,False);self.x.XCloseDisplay(self.display);self.display=None
