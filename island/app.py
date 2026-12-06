from datetime import datetime
import math
import os
import signal
import subprocess
import sys
from pathlib import Path
import cairo
import gi
gi.require_version('Gtk','3.0')
gi.require_version('Gdk','3.0')
from gi.repository import Gtk, Gdk, Gio, GLib, Pango
from .notifications import Notifications
from .layout import panel_metrics
from .motion import MorphFrame, Spring, island_region
from .droplet import Droplet
from .hotkey import Hotkey
from .weather import Weather
from .config import Config
from .services import Windows, Keyboard, Audio, Network, Bluez, Battery, CpuTemperature, background


def button(label=None, icon=None, callback=None):
    b=Gtk.Button(label=label) if label else Gtk.Button()
    if icon: b.set_image(Gtk.Image.new_from_icon_name(icon,Gtk.IconSize.BUTTON))
    b.set_relief(Gtk.ReliefStyle.NONE)
    b.set_can_focus(False)
    if callback: b.connect('clicked',lambda *_:callback())
    return b


def label(text):
    w=Gtk.Label(label=text); w.set_xalign(0)
    w.set_ellipsize(Pango.EllipsizeMode.END)
    return w


class Island(Gtk.Application):
    def __init__(self):
        super().__init__(application_id='io.github.floatingisland.Desktop',flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.config=Config(); self.window=None
        self.connect('activate',self.activate_app)
        self.connect('command-line',self.command_line)
        self.connect('shutdown',self.shutdown_app)

    def command_line(self,app,cmd):
        args=cmd.get_arguments()[1:]
        if '--quit' in args: self.quit(); return 0
        self.activate()
        if '--settings' in args: self.settings()
        elif '--expand' in args: self.expand(True)
        elif '--collapse' in args: self.expand(False)
        elif '--toggle' in args: self.toggle_visibility()
        return 0

    def activate_app(self,*_):
        if self.window: return
        self.windows=Windows(); self.keyboard=Keyboard(); self.audio=Audio()
        self.network=Network(); self.bluez=Bluez(); self.battery=Battery()
        self.cpu_temperature=CpuTemperature(); self.temperature_timer=0; self.last_temperature=None
        self.notifications=Notifications(enabled=False); self.revealed_notifications=set()
        self.weather=Weather(self.config); self.clock_timer=0; self.weather_timer=0; self.location_dialog=None
        self.auto_hidden=False; self.autohide_timer=0; self.desktop_monitor=None; self.hotkey=None
        self.expanded=False; self.open_timer=0; self.close_timer=0; self.busy=0
        self.popovers=[]; self.settings_window=None; self.audio_sync=False
        self.window=Gtk.ApplicationWindow(application=self,title='Floating Island')
        w=self.window
        w.set_name('island'); w.set_decorated(False); w.set_resizable(False)
        w.set_skip_taskbar_hint(True); w.set_skip_pager_hint(True)
        w.set_type_hint(Gdk.WindowTypeHint.DOCK); w.set_keep_above(True)
        w.stick(); w.set_accept_focus(False); w.set_focus_on_map(False)
        visual=w.get_screen().get_rgba_visual()
        if visual: w.set_visual(visual)
        w.set_app_paintable(True)
        w.connect('draw',self.draw_background)
        w.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK|Gdk.EventMask.LEAVE_NOTIFY_MASK)
        w.connect('enter-notify-event',self.enter)
        w.connect('leave-notify-event',self.leave)
        w.connect('key-press-event',self.key)
        w.connect('size-allocate',self.allocated)
        self.droplet=Droplet(self); w.connect('unmap',self.droplet.hide)
        self.outer=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0)
        self.motion_frame=MorphFrame(); self.motion_frame.add(self.outer); w.add(self.motion_frame)
        self.motion_tick=0; self.motion_pending=0; self.motion_spring=None
        self.cap=Gtk.Box(spacing=10); self.cap.set_name('island-capsule'); self.cap.set_halign(Gtk.Align.CENTER)
        self.outer.pack_start(self.cap,False,False,0)
        self.dot=button(icon='view-grid-symbolic',callback=lambda:self.expand(not self.expanded));
        self.cap.pack_start(self.dot,False,False,2)
        # Status strip: each value has an icon that says what it is and a colour for its state.
        self.summary=button(callback=lambda:self.expand(not self.expanded))
        strip=Gtk.Box(spacing=16); self.summary.add(strip)
        def status_item():
            box=Gtk.Box(spacing=5); image=Gtk.Image(); image.set_pixel_size(18)
            text=Gtk.Label(); box.pack_start(image,False,False,0); box.pack_start(text,False,False,0)
            strip.pack_start(box,False,False,0); return box,image,text
        self.keyboard_item=status_item(); self.network_item=status_item()
        self.audio_item=status_item(); self.battery_item=status_item(); self.temperature_item=status_item()
        # A fixed width keeps the capsule from resizing every time the reading changes.
        self.temperature_item[2].set_width_chars(4); self.temperature_item[2].set_xalign(0)
        self.summary_label=self.keyboard_item[2]
        self.summary_label.set_ellipsize(Pango.EllipsizeMode.END); self.summary_label.set_width_chars(1)
        self.cap.pack_start(self.summary,False,False,0)
        self.notification_badge=button('0',icon='preferences-system-notifications-symbolic',callback=self.show_notifications)
        self.notification_badge.set_always_show_image(True)
        self.notification_badge.get_style_context().add_class('notification-badge')
        self.notification_badge.set_no_show_all(True)
        self.cap.pack_start(self.notification_badge,False,False,0)
        self.cap.pack_start(button(icon='emblem-system-symbolic',callback=self.settings),False,False,2)
        self.reveal=Gtk.Revealer(); self.outer.pack_start(self.reveal,True,True,0)
        self.panel=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        self.panel.set_name('expanded-panel')
        self.panel.set_border_width(16); self.reveal.add(self.panel)
        info=Gtk.Box(spacing=12)
        self.panel.pack_start(info,False,False,0)
        clock_card=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=7)
        clock_card.set_valign(Gtk.Align.CENTER); clock_card.set_hexpand(True)
        self.clock_label=label(''); self.clock_label.get_style_context().add_class('clock')
        self.date_label=label(''); self.date_label.set_line_wrap(True)
        clock_card.pack_start(self.clock_label,False,False,0); clock_card.pack_start(self.date_label,False,False,0)
        credit=Gtk.LinkButton.new_with_label('https://open-meteo.com/','الطقس: Open-Meteo')
        credit.set_halign(Gtk.Align.START); credit.set_can_focus(False)
        clock_card.pack_start(credit,False,False,0)
        info.pack_start(clock_card,True,True,0)
        self.weather_card=Gtk.Frame(); self.weather_card.set_size_request(168,168)
        self.weather_card.get_style_context().add_class('weather-card')
        weather_box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=3,margin=9)
        self.weather_card.add(weather_box); info.pack_end(self.weather_card,False,False,0)
        self.weather_city=label('الطقس'); self.weather_city.set_max_width_chars(21)
        weather_box.pack_start(self.weather_city,False,False,0)
        now=Gtk.Box(spacing=7); self.weather_icon=Gtk.Image.new_from_icon_name('weather-few-clouds-symbolic',Gtk.IconSize.DIALOG)
        self.weather_icon.set_pixel_size(max(12,round(30*getattr(self,'layout_scale',1)))); now.pack_start(self.weather_icon,False,False,0)
        self.weather_temp=label('— °C'); self.weather_temp.get_style_context().add_class('temperature'); now.pack_start(self.weather_temp,False,False,0)
        weather_box.pack_start(now,False,False,0)
        self.weather_description=label('حدّد موقعك لعرض الطقس'); self.weather_description.set_max_width_chars(23)
        weather_box.pack_start(self.weather_description,False,False,0)
        self.weather_range=label('العليا —°  /  الصغرى —°'); weather_box.pack_start(self.weather_range,False,False,0)
        self.location_button=button('تحديد الموقع',callback=self.choose_location)
        weather_box.pack_start(self.location_button,False,False,0)
        self.weather.connect('changed',self.update_weather)
        self.panel.pack_start(Gtk.Separator(),False,False,0)
        self.panel.pack_start(label('النوافذ المفتوحة'),False,False,0)
        scroll=Gtk.ScrolledWindow(); scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(66); scroll.set_max_content_height(100); scroll.set_propagate_natural_height(True)
        self.apps=Gtk.FlowBox(); self.apps.set_selection_mode(Gtk.SelectionMode.NONE)
        self.apps.set_max_children_per_line(9); self.apps.set_min_children_per_line(1)
        self.app_scroll=scroll
        scroll.add(self.apps); self.panel.pack_start(scroll,True,True,0)
        self.panel.pack_start(Gtk.Separator(),False,False,0)
        self.controls=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8); self.panel.pack_start(self.controls,False,False,0)
        self.keyboard_button=button(callback=self.keyboard.next); self.controls.pack_start(self.keyboard_button,False,False,0)
        self.audio_box=Gtk.Box(spacing=8); self.controls.pack_start(self.audio_box,False,False,0)
        self.mute=button(icon='audio-volume-high-symbolic',callback=self.audio.toggle); self.audio_box.pack_start(self.mute,False,False,0)
        self.scale=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0,100,1); self.scale.set_hexpand(True); self.scale.set_size_request(150,-1)
        self.scale.connect('value-changed',self.volume_changed)
        self.scale.connect('button-press-event',lambda *_:self.hold())
        self.scale.connect('button-release-event',lambda *_:self.release())
        self.audio_box.pack_start(self.scale,True,True,0)
        self.outputs=button(icon='audio-speakers-symbolic',callback=self.output_menu); self.outputs.set_tooltip_text('جهاز إخراج الصوت')
        self.audio_box.pack_start(self.outputs,False,False,0)
        row=Gtk.Box(spacing=8); self.controls.pack_start(row,False,False,0)
        self.netbutton=button(callback=self.network_menu); self.netbutton.set_hexpand(True); row.pack_start(self.netbutton,True,True,0)
        self.btbutton=button(callback=self.bluetooth_menu); row.pack_start(self.btbutton,False,False,0)
        self.batlabel=label(''); self.controls.pack_start(self.batlabel,False,False,0)
        self.notification_section=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5)
        self.panel.pack_start(self.notification_section,False,False,0)
        notification_head=Gtk.Box(spacing=5)
        self.notification_section.pack_start(notification_head,False,False,0)
        self.notification_heading=label('الإشعارات'); notification_head.pack_start(self.notification_heading,True,True,0)
        self.notifications_read_all=button('قراءة الكل',callback=self.notifications.mark_read)
        self.notifications_read_all.set_tooltip_text('اعتبار الكل مقروءًا داخل الجزيرة فقط')
        notification_head.pack_start(self.notifications_read_all,False,False,0)
        self.notifications_clear_all=button('مسح الكل',callback=self.notifications.clear)
        self.notifications_clear_all.set_tooltip_text('مسح قائمة الجزيرة فقط، دون حذف رسائل البرامج')
        notification_head.pack_start(self.notifications_clear_all,False,False,0)
        self.notification_status=label('جارٍ الاتصال بخدمة الإشعارات…')
        self.notification_status.set_line_wrap(True)
        self.notification_section.pack_start(self.notification_status,False,False,0)
        self.notification_scroll=Gtk.ScrolledWindow()
        self.notification_scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        self.notification_scroll.set_propagate_natural_height(True)
        self.notification_rows=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5)
        self.notification_scroll.add(self.notification_rows)
        self.notification_section.pack_start(self.notification_scroll,True,True,0)
        self.notification_widgets={}
        self.notifications.connect('changed',self.queue_notifications)
        self.status=label(self.config.warning); self.status.set_line_wrap(True); self.panel.pack_start(self.status,False,False,0)
        self.desktop_scroll=Gtk.ScrolledWindow()
        self.desktop_scroll.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.NEVER)
        self.desktop_scroll.set_min_content_height(40)
        self.desktop_icons=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=4)
        self.desktop_scroll.add(self.desktop_icons)
        self.panel.pack_start(self.desktop_scroll,False,False,0)
        foot=Gtk.Box(spacing=8); self.panel.pack_start(foot,False,False,0)
        foot.pack_end(button('خروج',callback=self.quit),False,False,0)
        foot.pack_end(button('الإعدادات',callback=self.settings),False,False,0)
        self.registration_label=label('Register Bahaalden Hashim')
        self.registration_label.set_halign(Gtk.Align.CENTER)
        self.registration_label.set_tooltip_text('مسجّل باسم بهاء الدين هاشم')
        self.registration_label.get_style_context().add_class('registration')
        self.panel.pack_end(self.registration_label,False,False,0)
        for s in [self.keyboard,self.audio,self.network,self.bluez,self.battery]: s.connect('changed',self.update)
        self.windows.connect('changed',self.window_changed)
        Gdk.Screen.get_default().connect('monitors-changed',self.screen_changed)
        Gdk.Screen.get_default().connect('size-changed',self.screen_changed)
        self.layout_scale=1.0; self.layout_bases=[]
        def remember(widget):
            if isinstance(widget,Gtk.Box): self.layout_bases.append((widget,widget.get_spacing(),widget.get_border_width(),widget.get_margin_top(),widget.get_margin_bottom(),widget.get_margin_start(),widget.get_margin_end()))
            if isinstance(widget,Gtk.Container):
                for child in widget.get_children(): remember(child)
        remember(self.panel)
        self.css=Gtk.CssProvider(); Gtk.StyleContext.add_provider_for_screen(w.get_screen(),self.css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.last_temperature=self.cpu_temperature.read()
        if self.cpu_temperature.present: self.temperature_timer=GLib.timeout_add_seconds(3,self.temperature_tick)
        self.apply_style(); w.show_all(); self.update(); self.update_weather(); self.update_clock(); self.window_changed(); self.position()
        self.notifications.set_enabled(self.config['notifications_enabled']); self.update_notifications()
        self.configure_autohide()
        self.setup_desktop()
        self.finish_motion()
        self.configure_shortcut()
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT,signal.SIGTERM,self.stop)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT,signal.SIGINT,self.stop)

    def stop(self): self.quit(); return False

    def draw_background(self,w,cr):
        cr.set_operator(cairo.OPERATOR_SOURCE); cr.set_source_rgba(0,0,0,0); cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        width,height=self.motion_frame.visual or (w.get_allocated_width(),w.get_allocated_height())
        x=(w.get_allocated_width()-width)//2
        Gtk.render_background(w.get_style_context(),cr,x,0,width,height)
        Gtk.render_frame(w.get_style_context(),cr,x,0,width,height)
        return False

    def apply_style(self):
        s=getattr(self,'layout_scale',1.0)
        c=self.config['color']; r,g,b=[int(c[i:i+2],16) for i in (1,3,5)]
        stylesheet=f'''
        #island {{ background-color: rgba({r},{g},{b},{self.config['opacity']}); color: #edf2ff; font-family: Inter, "Noto Sans Arabic UI", sans-serif; font-size: 19px; font-weight: 500; border-radius: 20px; border: 1px solid #000000; }}
        #island button {{ color: #edf2ff; border-radius: 12px; padding: 7px; background: transparent; border: none; box-shadow: none; }}
        #island #island-capsule {{ font-size: 19px; }}
        #island .notification-badge {{ min-width: 0; min-height: 0; padding: 3px; }}
        #island button:hover {{ background: #333e54; }}
        #island .clock {{ font-size: 34px; font-weight: bold; }}
        #island .temperature {{ font-size: 24px; font-weight: bold; }}
        #island .weather-card {{ border-radius: 16px; background: rgba(120,150,200,0.09); border: 1px solid #414e64; }}
        #island .weather-card > border {{ border: none; }}
        #island .bluetooth-on {{ background: #244b75; color: #b9ddff; }}
        #island .bluetooth-off {{ background: #30333b; color: #c3c7d0; }}
        #island .active {{ background: #334d76; border-bottom: 2px solid #8cbcff; }}
        #island label {{ color: #edf2ff; font-weight: 500; }}
        #island label.status-ok, #island image.status-ok {{ color: #5dcaa5; }}
        #island label.status-warn, #island image.status-warn {{ color: #efb04a; }}
        #island label.status-bad, #island image.status-bad {{ color: #f07878; }}
        #island scale highlight {{ background: #8cbcff; }}
        #island separator {{ background: #394052; }}
        #island #expanded-panel {{ font-size: {max(8,19*s):.2f}px; }}
        #island #expanded-panel button {{ padding: {max(1,7*s):.2f}px; min-height: 0; min-width: 0; border-radius: {12*s:.2f}px; }}
        #island #expanded-panel .notification-unread {{ border-right: 2px solid #8cbcff; background: rgba(120,150,200,0.08); }}
        #island #expanded-panel .registration {{ color: #a7b3c9; font-size: {max(8,14*s):.2f}px; }}
        #island #expanded-panel .clock {{ font-size: {40*s:.2f}px; }}
        #island #expanded-panel .temperature {{ font-size: {28*s:.2f}px; }}
        #island #expanded-panel scale {{ padding: {5*s:.2f}px; min-height: 0; }}
        #island #expanded-panel scale trough {{ min-height: {max(2,4*s):.2f}px; }}
        #island #expanded-panel scale slider {{ min-width: {max(7,16*s):.2f}px; min-height: {max(7,16*s):.2f}px; margin: 0; }}
        #island #expanded-panel flowbox {{ padding: 0; }}
        #island #expanded-panel flowboxchild {{ padding: {2*s:.2f}px; min-height: 0; min-width: 0; }}
        #island #expanded-panel .weather-card {{ border-radius: {16*s:.2f}px; }}
        '''.encode()
        if stylesheet!=getattr(self,'last_stylesheet',None):
            self.css.load_from_data(stylesheet); self.last_stylesheet=stylesheet
        self.reveal.set_transition_type(Gtk.RevealerTransitionType.NONE)
        self.reveal.set_transition_duration(140)

    def screen_changed(self,*_):
        if self.expanded: self.layout_panel()
        else: self.shrink()
        self.position()

    def position(self):
        if not self.window: return
        display=Gdk.Display.get_default(); n=display.get_n_monitors()
        if not n: return
        m=display.get_monitor(min(self.config['monitor'],n-1)); rect=m.get_geometry()
        geometry=getattr(getattr(self,'motion_frame',None),'geometry',None)
        width,height=geometry or self.window.get_size()
        x=max(rect.x,min(rect.x+rect.width-width,rect.x+(rect.width-width)//2+self.config['offset']))
        target=(x,rect.y+min(self.config['top'],max(0,rect.height-height)))
        if getattr(self,'last_position',None)!=target:
            self.window.move(*target); self.last_position=target

    def allocated(self,w,allocation):
        # Shape both the visible and input regions, so invisible corners pass clicks through.
        width,height=self.motion_frame.visual or (allocation.width,allocation.height)
        offset=(allocation.width-width)//2
        if getattr(self,'last_shape',None)==(width,height,offset):
            self.position(); self.follow_droplet(); return
        self.last_shape=(width,height,offset)
        # Collapsed: a full capsule. Expanded: soft rounded corners on all four
        # sides, sized from the panel width so the top corners stay seamlessly
        # attached to the capsule. Width/height and opacity are untouched.
        region=island_region(width,height,offset)
        if w.get_window():
            w.get_window().input_shape_combine_region(region,0,0)
            w.get_window().shape_combine_region(region,0,0)
        self.position(); self.follow_droplet()

    def follow_droplet(self):
        if getattr(self,'droplet',None): self.droplet.follow()

    def enter(self,*_):
        if self.close_timer: GLib.source_remove(self.close_timer); self.close_timer=0
        if self.config['hover_open'] and not self.expanded and not self.open_timer and (self.motion_tick or GLib.get_monotonic_time()>=getattr(self,'hover_until',0)):
            self.open_timer=GLib.timeout_add(self.config['open_delay'],self.hover_open)
        return False

    def hover_open(self):
        self.open_timer=0
        if self.config['hover_open']: self.expand(True)
        return False

    def leave(self,w,event):
        if event.detail==Gdk.NotifyType.INFERIOR: return False
        if self.open_timer: GLib.source_remove(self.open_timer); self.open_timer=0
        self.schedule_close(); return False

    def schedule_close(self):
        if self.close_timer: GLib.source_remove(self.close_timer)
        self.close_timer=GLib.timeout_add(self.config['close_delay'],self.maybe_close)

    def maybe_close(self):
        self.close_timer=0
        if self.busy or any(p.get_visible() for p in self.popovers) or self.settings_window or self.location_dialog: return False
        pointer=Gdk.Display.get_default().get_default_seat().get_pointer()
        _,x,y=pointer.get_position(); wx,wy,width,height=self.visible_bounds()
        if not self.expanded and self.edge_contains(x,y,(wx,wy,width,height)): return False
        if not (wx<=x<wx+width and wy<=y<wy+height) and not self.droplet.contains(x,y):
            self.expand(False)
            if self.config['auto_hide']: GLib.timeout_add(200,self.hide_island)
        return False

    def hold(self): self.busy+=1; return False
    def release(self): self.busy=max(0,self.busy-1); self.schedule_close(); return False

    def expand(self,expanded):
        if not expanded and self.busy: return
        if expanded:
            self.show_island()
        previous=self.expanded
        start=self.motion_frame.visual or tuple(self.window.get_size())
        animate=self.config['animations'] and (previous!=expanded or self.motion_tick)
        if animate:
            self.layout_capsule()  # fit the status strip to the current width before sizing the canvas
            self.motion_frame.visual=start
            self.motion_frame.geometry=self.motion_canvas_size()
            self.motion_frame.content=tuple(self.panel_size())
            self.motion_frame.queue_resize()
        self.motion_preparing=animate
        self.expanded=expanded
        if not expanded:
            self.revealed_notifications.clear()
            self.update_notifications()
            self.hover_until=GLib.get_monotonic_time()+400000
            if self.open_timer: GLib.source_remove(self.open_timer); self.open_timer=0
        if expanded:
            if animate and not previous and not self.motion_tick: self.panel.set_opacity(0)
            self.cap.set_size_request(-1,-1)
            self.panel.show()
            self.update_notifications(relayout=False)
            self.layout_panel()
            self.update_clock(); self.weather.refresh()
            if not self.weather_timer: self.weather_timer=GLib.timeout_add_seconds(900,self.weather_tick)
        else:
            for name in ('clock_timer','weather_timer'):
                timer=getattr(self,name,0)
                if timer: GLib.source_remove(timer); setattr(self,name,0)
        self.motion_preparing=False
        if expanded: self.droplet.open()
        else: self.droplet.close()
        self.reveal.set_reveal_child(expanded or animate)
        if animate:
            if self.motion_pending: GLib.source_remove(self.motion_pending)
            self.motion_pending=GLib.timeout_add(25,self.start_motion,start)
        else:
            self.finish_motion()


    def visible_bounds(self):
        x,y=self.window.get_position()
        width,height=self.window.get_size()
        visual=self.motion_frame.visual
        if visual:
            x+=(width-visual[0])//2
            width,height=visual
        return x,y,width,height

    def layout_capsule(self):
        # The capsule keeps the same font, spacing and text constraint in both states.
        self.cap.set_size_request(-1,-1)
        self.cap.set_spacing(10)
        self.summary_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.summary_label.set_width_chars(1)
        self.summary_label.set_max_width_chars(-1)
        visible=[w for w in self.cap.get_children() if w.get_visible()]
        other=sum(w.get_preferred_width()[1] for w in visible if w is not self.summary)+10*max(0,len(visible)-1)
        letter=max(1,self.summary.create_pango_layout('M').get_pixel_size()[0])
        width=self.panel_size()[0]
        available=width-other-4
        self.fit_status_strip(available)
        label=self.summary_label.get_preferred_width()[1] if self.summary_label.get_visible() else 0
        rest=self.summary.get_preferred_width()[1]-label
        self.summary_label.set_max_width_chars(max(1,(available-rest)//letter))
        # The strip may have just been narrowed; keep the remembered capsule size current.
        self.capsule_dimensions=(self.cap.get_preferred_width()[1]+2,self.cap.get_preferred_height()[1]+2)

    def fit_status_strip(self,available):
        # On a narrow island, tighten the spacing first, then drop numbers
        # (the coloured icons and their tooltips still tell the state).
        strip=self.summary.get_child()
        values=[self.audio_item,self.temperature_item,self.battery_item]
        for box,image,text in values:
            shown=box.get_visible() and bool(text.get_text())
            text.set_visible(shown); text.set_no_show_all(not shown)
        for spacing in (16,10,6):
            strip.set_spacing(spacing)
            if self.summary.get_preferred_width()[1]<=available: return
        for box,image,text in values:
            if text.get_visible():
                text.set_visible(False)
                if self.summary.get_preferred_width()[1]<=available: return

    def capsule_size(self):
        self.layout_capsule()
        self.capsule_dimensions=(self.cap.get_preferred_width()[1]+2,self.cap.get_preferred_height()[1]+2)
        return self.capsule_dimensions

    def motion_canvas_size(self):
        width,height=self.panel_size()
        capsule=getattr(self,'capsule_dimensions',(0,0))
        return max(width,capsule[0]),max(height,capsule[1])

    def start_motion(self,start):
        self.motion_pending=0
        target=tuple(self.panel_size()) if self.expanded else self.capsule_size()
        if not self.motion_spring: self.motion_spring=Spring(*start)
        self.motion_spring.target=list(target)
        if not self.motion_tick:
            self.motion_time=0
            self.motion_tick=self.window.add_tick_callback(self.animate_motion)
        return False

    def animate_motion(self,widget,clock):
        now=clock.get_frame_time()
        dt=min(.05,(now-self.motion_time)/1000000) if self.motion_time else 1/60
        self.motion_time=now
        done=self.motion_spring.step(dt)
        width,height=[max(1,round(v)) for v in self.motion_spring.value]
        self.motion_frame.visual=(width,height)
        self.allocated(self.window,self.window.get_allocation())
        self.window.queue_draw()
        cap_height=self.cap.get_preferred_height()[1]
        full_height=self.motion_frame.content[1]
        progress=max(0,min(1,(height-cap_height)/max(1,full_height-cap_height)))
        self.panel.set_opacity(max(0,min(1,(progress-.15)/.7)))
        self.position()
        if done:
            self.motion_tick=0; self.finish_motion(); return False
        return True

    def finish_motion(self):
        if self.motion_tick:
            self.window.remove_tick_callback(self.motion_tick); self.motion_tick=0
        if self.motion_pending:
            GLib.source_remove(self.motion_pending); self.motion_pending=0
        was_moving=self.motion_spring is not None
        self.motion_spring=None
        if self.config['animations']:
            self.motion_frame.geometry=self.motion_canvas_size()
            self.motion_frame.content=self.motion_frame.geometry
            self.motion_frame.visual=tuple(self.panel_size()) if self.expanded else self.capsule_size()
        else:
            self.motion_frame.geometry=None; self.motion_frame.content=None; self.motion_frame.visual=None
        self.panel.set_opacity(1)
        self.reveal.set_reveal_child(self.expanded)
        self.motion_frame.queue_resize()
        if self.expanded:
            if not was_moving: self.layout_panel()
        else:
            self.panel.hide()
            self.panel.set_size_request(-1,-1); self.shrink()
            if self.config['auto_hide']: self.hide_island()

    def panel_size(self):
        display=Gdk.Display.get_default()
        rect=display.get_monitor(min(self.config['monitor'],display.get_n_monitors()-1)).get_geometry()
        return min(self.config['width'],rect.width-20), min(self.config['height'],rect.height-12)

    def layout_panel(self):
        width,height=self.panel_size()
        if self.config['animations'] and not self.motion_tick and not self.motion_pending and not getattr(self,'motion_preparing',False):
            self.motion_frame.geometry=self.motion_canvas_size(); self.motion_frame.content=(width,height)
            self.motion_frame.visual=(width,height)
            self.motion_frame.queue_resize()
        self.layout_capsule()
        # Retain the fitted scale for a given panel size. Reopening, notification
        # updates and animation completion must not enlarge then shrink the font.
        if getattr(self,'fitted_panel_size',None)!=(width,height):
            self.layout_scale=panel_metrics(width,height)
            self.fitted_panel_size=(width,height)
        self.apply_panel_metrics()
        # Reserve the capsule's natural height, independent of expanded sizing.
        cap_height=self.cap.get_preferred_height()[1]
        self.panel.set_size_request(max(1,width),max(1,height-cap_height))
        self.fit_attempts=0
        GLib.idle_add(self.fit_panel)

    def apply_panel_metrics(self):
        s=self.layout_scale
        for widget,spacing,border,top,bottom,start,end in self.layout_bases:
            widget.set_spacing(round(spacing*s)); widget.set_border_width(round(border*s))
            widget.set_margin_top(round(top*s)); widget.set_margin_bottom(round(bottom*s))
            widget.set_margin_start(round(start*s)); widget.set_margin_end(round(end*s))
        for widgets in self.notification_widgets.values():
            widgets['row'].set_border_width(max(2,round(6*s)))
            widgets['row'].set_spacing(max(1,round(4*s)))
        side=round(168*s); self.weather_card.set_size_request(side,side)
        self.weather_icon.set_pixel_size(max(12,round(30*s)))
        self.scale.set_size_request(round(150*s),-1)
        self.notification_scroll.set_max_content_height(-1)
        self.notification_scroll.set_min_content_height(max(28,round(56*s)))
        self.notification_scroll.set_max_content_height(max(56,round(126*s)))
        self.app_scroll.set_max_content_height(-1)
        self.app_scroll.set_min_content_height(round(66*s)); self.app_scroll.set_max_content_height(round(100*s))
        self.desktop_scroll.set_min_content_height(max(16,round(36*s)))
        for child in self.desktop_icons.get_children():
            image=child.get_image()
            if image: image.set_pixel_size(max(14,round(24*s)))
        self.apps.set_column_spacing(round(6*s)); self.apps.set_row_spacing(round(6*s))
        def images(widget):
            if isinstance(widget,Gtk.Image) and widget is not self.weather_icon:
                pix=widget.get_pixbuf() if widget.get_storage_type()==Gtk.ImageType.PIXBUF else None
                if pix:
                    if not hasattr(widget,'original_icon'): widget.original_icon=pix
                    side=max(12,round(30*s)); widget.set_from_pixbuf(widget.original_icon.scale_simple(side,side,2))
                else: widget.set_pixel_size(max(10,round(16*s)))
            if isinstance(widget,Gtk.Button):
                child=widget.get_child()
                if isinstance(child,Gtk.Label): child.set_ellipsize(Pango.EllipsizeMode.END)
            if isinstance(widget,Gtk.Container):
                for child in widget.get_children(): images(child)
        images(self.panel)
        for child in self.desktop_icons.get_children():
            child.get_image().set_pixel_size(max(14,round(24*s)))
        self.apply_style()

    def fit_panel(self):
        if getattr(self,'closing',False): return False
        if not self.expanded: return False
        width,height=self.panel_size()
        # Measure natural content without the user's size request masking it.
        self.panel.set_size_request(-1,-1)
        minimum=self.panel.get_preferred_height_for_width(max(1,width))[1]
        needed_width=self.panel.get_preferred_width()[0]
        available=height-self.cap.get_preferred_height()[1]
        if (minimum>available or needed_width>width) and self.fit_attempts<10:
            ratio=min(available/max(1,minimum),width/max(1,needed_width))
            self.layout_scale=max(.28,self.layout_scale*min(.94,ratio*.96))
            self.apply_panel_metrics(); self.fit_attempts+=1
            GLib.idle_add(self.fit_panel)
        self.panel.set_size_request(max(1,width),max(1,available))
        if not self.motion_frame.geometry: self.window.resize(width,height)
        return False

    def shrink(self):
        if getattr(self,'closing',False): return False
        if self.motion_tick or self.motion_pending: return False
        if not self.expanded and not self.reveal.get_child_revealed():
            self.panel.hide()
            self.layout_capsule()
        if self.config['animations']:
            self.motion_frame.visual=self.capsule_size() if not self.expanded else tuple(self.panel_size())
            self.motion_frame.geometry=self.motion_canvas_size(); self.motion_frame.content=self.motion_frame.geometry
            self.motion_frame.queue_resize()
            self.allocated(self.window,self.window.get_allocation()); self.window.queue_draw()
        else: self.window.resize(1,1)
        self.position(); return False

    def key(self,w,e):
        if e.keyval==Gdk.KEY_Escape: self.expand(False); return True
        return False

    def window_changed(self,*_):
        for child in self.apps.get_children(): self.apps.remove(child)
        for win in self.windows.items(self.config['all_workspaces']):
            b=button(callback=lambda w=win:self.choose_window(w))
            pix=win.get_icon()
            b.set_image(Gtk.Image.new_from_pixbuf(pix.scale_simple(30,30,2)) if pix else Gtk.Image.new_from_icon_name('application-x-executable',Gtk.IconSize.LARGE_TOOLBAR))
            space=win.get_workspace()
            b.set_tooltip_text(win.get_name()+(f' · {space.get_name()}' if space else ''))
            if win.is_active(): b.get_style_context().add_class('active')
            self.apps.add(b)
        self.apps.show_all()
        if self.expanded: self.layout_panel()
        if self.config['hide_fullscreen'] and self.windows.fullscreen() and not self.busy and not self.settings_window and not self.location_dialog: self.window.hide()
        elif not self.auto_hidden: self.window.show()

    def choose_window(self,win):
        self.windows.activate(win,Gtk.get_current_event_time()); self.expand(False)

    def update(self,*_):
        c=self.config; k=self.keyboard; a=self.audio; n=self.network; bt=self.bluez
        self.update_status_strip()
        self.layout_capsule()
        self.keyboard_button.set_label('لغة لوحة المفاتيح: '+k.label+'   ↔')
        self.keyboard_button.set_sensitive(bool(k.layouts)); self.keyboard_button.set_visible(c['show_keyboard'])
        self.audio_box.set_visible(c['show_audio']); self.audio_box.set_sensitive(a.available)
        self.audio_box.set_tooltip_text(a.error if not a.available else None)
        self.audio_sync=True; self.scale.set_value(min(100,a.volume)); self.audio_sync=False
        self.mute.set_image(Gtk.Image.new_from_icon_name('audio-volume-muted-symbolic' if a.muted else 'audio-volume-high-symbolic',Gtk.IconSize.BUTTON))
        self.netbutton.set_tooltip_text(n.label)
        self.netbutton.set_label(n.label); self.netbutton.set_visible(c['show_network']); self.netbutton.set_sensitive(bool(n.client))
        powered=bool(bt.adapters and bt.prop(bt.adapters[0],'Powered',False))
        self.btbutton.set_label(('Bluetooth · مفعّل' if powered else 'Bluetooth · متوقف') if bt.adapters else 'Bluetooth غير متاح')
        style=self.btbutton.get_style_context()
        for cls in ('bluetooth-on','bluetooth-off'): style.remove_class(cls)
        style.add_class('bluetooth-on' if powered else 'bluetooth-off')
        self.btbutton.set_tooltip_text('الأزرق: مفعّل · الرمادي: متوقف' if bt.adapters else 'لا يوجد محول Bluetooth')
        self.btbutton.set_visible(c['show_bluetooth']); self.btbutton.set_sensitive(bool(bt.adapters))
        self.batlabel.set_text('البطارية: '+self.battery.label)
        self.batlabel.set_visible(c['show_battery'] and self.battery.present)
        self.shrink()

    def set_status(self,item,visible,icon,text,state,tip):
        box,image,label=item
        box.set_visible(visible); box.set_no_show_all(not visible)
        if not visible: return
        image.set_from_icon_name(icon,Gtk.IconSize.BUTTON); image.set_pixel_size(18)
        label.set_text(text); label.set_visible(bool(text)); label.set_no_show_all(not text)
        for widget in (image,label):
            style=widget.get_style_context()
            for cls in ('status-ok','status-warn','status-bad'): style.remove_class(cls)
            if state: style.add_class('status-'+state)
        box.set_tooltip_text(tip)

    def update_status_strip(self):
        c=self.config; k=self.keyboard; a=self.audio; n=self.network; b=self.battery
        self.set_status(self.keyboard_item,c['show_keyboard'],'input-keyboard-symbolic',k.label,None,'لغة لوحة المفاتيح: '+k.label)
        # Network: green connected, amber connecting or no internet, red disconnected.
        state=n.client.get_state() if n.client else 0
        ap=n.wifi.get_active_access_point() if n.wifi else None
        if state==70: tone,tip='ok','الشبكة: متصل بالإنترنت'
        elif state in (40,50,60): tone,tip='warn','الشبكة: جارٍ الاتصال' if state==40 else 'الشبكة: متصل دون إنترنت'
        else: tone,tip='bad','الشبكة: غير متصل'
        if tone=='bad': icon='network-offline-symbolic'
        elif ap:
            strength=ap.get_strength()
            icon='network-wireless-signal-'+('excellent' if strength>=75 else 'good' if strength>=50 else 'ok' if strength>=25 else 'weak')+'-symbolic'
            tip+=f' · Wi‑Fi {strength}%'
        else: icon='network-wired-symbolic'
        self.set_status(self.network_item,c['show_network'],icon,'',tone,tip)
        # Sound: the speaker icon shows the level; red when muted.
        level='muted' if a.muted or a.volume==0 else 'low' if a.volume<34 else 'medium' if a.volume<67 else 'high'
        self.set_status(self.audio_item,c['show_audio'],f'audio-volume-{level}-symbolic',f'{a.volume}%','bad' if a.muted else None,
                        'مستوى الصوت: '+('مكتوم' if a.muted else f'{a.volume}%'))
        # Battery: green from 50% or while charging, amber 20–49%, red below 20%.
        present=b.present
        if present:
            percent=round(b.prop('Percentage',0)); state=b.prop('State',0)
            charging=state==1; full=state==4
            tone='ok' if charging or full or percent>=50 else 'warn' if percent>=20 else 'bad'
            step=min(100,max(0,round(percent/10)*10))
            icon='battery-level-100-charged-symbolic' if full else f'battery-level-{step}'+('-charging' if charging else '')+'-symbolic'
            tip='البطارية: '+b.label+(' (يشحن)' if charging else '')
            self.set_status(self.battery_item,c['show_battery'],icon,f'{percent}%',tone,tip)
        else: self.set_status(self.battery_item,False,'','',None,'')
        # Processor: green below 60 °C, amber 60–79 °C, red from 80 °C.
        degrees=self.last_temperature
        visible=c['show_temperature'] and degrees is not None
        tone=None if degrees is None else 'ok' if degrees<60 else 'warn' if degrees<80 else 'bad'
        feel={'ok':'بارد','warn':'دافئ','bad':'ساخن'}.get(tone,'')
        self.set_status(self.temperature_item,visible,'xsi-cpu-symbolic',f'{degrees}°' if visible else '',tone,
                        f'حرارة المعالج: {degrees} °C ({feel})' if visible else '')

    def temperature_tick(self):
        degrees=self.cpu_temperature.read() if self.config['show_temperature'] else None
        if degrees!=self.last_temperature:
            # update() refits the strip, so a narrow island keeps its numbers hidden.
            self.last_temperature=degrees; self.update()
        return True

    def update_clock(self):
        now=datetime.now().astimezone()
        weekdays=('الاثنين','الثلاثاء','الأربعاء','الخميس','الجمعة','السبت','الأحد')
        months=('يناير','فبراير','مارس','أبريل','مايو','يونيو','يوليو','أغسطس','سبتمبر','أكتوبر','نوفمبر','ديسمبر')
        self.clock_label.set_text(now.strftime('%H:%M'))
        self.date_label.set_text(f'{weekdays[now.weekday()]}\n{now.day} {months[now.month-1]} {now.year}')
        if self.clock_timer: GLib.source_remove(self.clock_timer); self.clock_timer=0
        if self.expanded:
            self.clock_timer=GLib.timeout_add(max(100,round((60-now.second-now.microsecond/1000000)*1000)),self.clock_tick)

    def clock_tick(self):
        self.clock_timer=0; self.update_clock(); return False

    def weather_tick(self):
        if self.expanded: self.weather.refresh(); return True
        self.weather_timer=0; return False

    def update_weather(self,*_):
        weather=self.weather; place=weather.place; data=weather.data
        self.weather_city.set_text(place['city'] if place else 'الطقس')
        self.weather_city.set_tooltip_text(place['city'] if place else None)
        self.location_button.set_label('تغيير الموقع' if place else 'تحديد الموقع')
        if data:
            self.weather_icon.set_from_icon_name(data['icon'],Gtk.IconSize.DIALOG); self.weather_icon.set_pixel_size(max(12,round(30*getattr(self,'layout_scale',1))))
            self.weather_temp.set_text(f"{data['temperature']:.0f} °C")
            self.weather_range.set_text(f"العليا {data['high']:.0f}°  /  الصغرى {data['low']:.0f}°")
            self.weather_description.set_text(data['description']+(' · قديم' if weather.error else ''))
        else:
            self.weather_icon.set_from_icon_name('weather-few-clouds-symbolic',Gtk.IconSize.DIALOG); self.weather_icon.set_pixel_size(max(12,round(30*getattr(self,'layout_scale',1))))
            self.weather_temp.set_text('— °C'); self.weather_range.set_text('العليا —°  /  الصغرى —°')
            self.weather_description.set_text('جارٍ تحميل الطقس…' if weather.loading else ('الطقس غير متاح' if weather.error else 'حدّد موقعك لعرض الطقس'))
        self.weather_card.set_tooltip_text(weather.error or ('Open-Meteo · '+data['time'] if data else 'الموقع يُحفظ محليًا خارج المشروع'))

    def choose_location(self):
        if self.location_dialog: self.location_dialog.present(); return
        self.expand(True)
        dialog=Gtk.Dialog(title='موقع الطقس',transient_for=self.window)
        self.location_dialog=dialog
        dialog.add_button('إغلاق',Gtk.ResponseType.CLOSE); dialog.set_default_size(430,300)
        box=dialog.get_content_area(); box.set_border_width(16); box.set_spacing(10)
        help_label=label('الموقع يُحفظ في إعدادات حسابك فقط، خارج المشروع.'); help_label.set_line_wrap(True)
        box.pack_start(help_label,False,False,0)
        automatic=button('تحديد موقعي تلقائيًا (تقريبي)',callback=lambda:resolve(True))
        box.pack_start(automatic,False,False,0)
        row=Gtk.Box(spacing=7); entry=Gtk.Entry(); entry.set_placeholder_text('أو أدخل اسم المدينة بنفسك')
        row.pack_start(entry,True,True,0); search=button('بحث',callback=lambda:resolve(False)); row.pack_start(search,False,False,0)
        box.pack_start(row,False,False,0)
        message=label(''); message.set_line_wrap(True); box.pack_start(message,False,False,0)
        results=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4); box.pack_start(results,True,True,0)
        def selected(place):
            try: self.weather.set_location(place)
            except OSError: message.set_text('تعذر حفظ الموقع في إعدادات الحساب.'); return
            dialog.response(Gtk.ResponseType.CLOSE)
        def complete(places,error):
            if self.location_dialog is not dialog: return
            automatic.set_sensitive(True); search.set_sensitive(True)
            message.set_text(error or 'اختر الموقع لتأكيده وعرض طقسه:')
            for child in results.get_children(): results.remove(child)
            for place in places: results.pack_start(button(place['city'],callback=lambda p=place:selected(p)),False,False,0)
            results.show_all()
        def resolve(auto):
            if not auto and not entry.get_text().strip(): message.set_text('اكتب اسم المدينة أولًا.'); return
            if auto:
                consent=Gtk.MessageDialog(transient_for=dialog,modal=True,message_type=Gtk.MessageType.QUESTION,buttons=Gtk.ButtonsType.OK_CANCEL,text='السماح بتحديد موقعك التقريبي؟')
                consent.format_secondary_text('سيتصل التطبيق بخدمة ipwho.is التي سترى عنوان الإنترنت العام لتقدير المدينة. بعد تأكيد الموقع تُرسل إحداثياته إلى Open-Meteo لجلب الطقس. قد يكون الموقع غير دقيق مع VPN. لن يُحفظ عنوان الإنترنت أو الموقع داخل المشروع.')
                answer=consent.run(); consent.destroy()
                if answer!=Gtk.ResponseType.OK: return
            automatic.set_sensitive(False); search.set_sensitive(False); message.set_text('جارٍ البحث…')
            self.weather.resolve(entry.get_text().strip(),auto,complete)
        entry.connect('activate',lambda *_:resolve(False))
        clear=button('حذف الموقع المحفوظ',callback=lambda:forget())
        clear.set_sensitive(bool(self.weather.place)); box.pack_start(clear,False,False,0)
        def forget():
            try: self.weather.clear_location()
            except OSError: message.set_text('تعذر حذف الموقع من الإعدادات.'); return
            dialog.response(Gtk.ResponseType.CLOSE)
        def closed(*_): self.location_dialog=None; dialog.destroy(); self.schedule_close()
        dialog.connect('response',closed)
        dialog.connect('key-press-event',lambda w,e:(dialog.response(Gtk.ResponseType.CLOSE) or True) if e.keyval==Gdk.KEY_Escape else False)
        dialog.show_all(); dialog.present()

    def queue_notifications(self,*_):
        if getattr(self,'closing',False) or getattr(self,'notification_refresh_pending',False): return
        self.notification_refresh_pending=True
        def flush():
            self.notification_refresh_pending=False
            self.update_notifications()
            return False
        GLib.idle_add(flush)

    def show_notifications(self):
        self.expand(True)
        self.notification_scroll.get_vadjustment().set_value(0)

    def reveal_notification(self,key):
        if key in self.revealed_notifications: self.revealed_notifications.remove(key)
        else: self.revealed_notifications.add(key)
        self.update_notifications()

    def update_notifications(self,*_,relayout=True):
        if getattr(self,'closing',False): return
        service=self.notifications; store=service.store
        enabled=self.config['notifications_enabled']
        unread=store.unread
        self.notification_badge.set_label(str(unread) if unread else '!')
        self.notification_badge.set_tooltip_text(service.error or f'{unread} إشعارًا لم تراجعه داخل الجزيرة')
        self.notification_badge.set_visible(enabled and bool(unread or service.error))
        self.notification_section.set_visible(enabled)
        has_rows=enabled and bool(store.items)
        self.panel.set_child_packing(self.app_scroll,not has_rows,not has_rows,0,Gtk.PackType.START)
        self.panel.set_child_packing(self.notification_section,has_rows,has_rows,0,Gtk.PackType.START)
        self.notification_heading.set_text(f'الإشعارات · {unread} جديد')
        self.notifications_read_all.set_sensitive(bool(unread))
        self.notifications_clear_all.set_sensitive(bool(store.items))
        status=service.error or ('' if service.available else 'جارٍ الاتصال بخدمة الإشعارات…')
        if not store.items and service.available: status='لا توجد إشعارات منذ تشغيل الجزيرة.'
        self.notification_status.set_text(status); self.notification_status.set_visible(bool(status))
        value=self.notification_scroll.get_vadjustment().get_value()
        versions=getattr(self,'notification_versions',{})
        self.revealed_notifications.intersection_update(key for key,item in store.items.items() if versions.get(key)==item.revision)
        self.notification_versions={key:item.revision for key,item in store.items.items()}
        for child in self.notification_rows.get_children(): self.notification_rows.remove(child)
        self.notification_widgets={}
        if not self.expanded:
            self.notification_scroll.hide()
            if self.window: GLib.idle_add(self.shrink)
            return
        scale=getattr(self,'layout_scale',1.0)
        for item in store.items.values():
            row=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=max(2,round(4*scale)))
            row.set_border_width(max(2,round(6*scale)))
            if item.unread: row.get_style_context().add_class('notification-unread')
            meta=Gtk.Box(spacing=5); row.pack_start(meta,False,False,0)
            image=Gtk.Image.new_from_icon_name(item.icon,Gtk.IconSize.MENU); image.set_pixel_size(max(10,round(16*scale)))
            meta.pack_start(image,False,False,0)
            app_label=label(('● ' if item.unread else '')+item.app+' · '+item.received.strftime('%H:%M'))
            app_label.set_width_chars(1); app_label.set_tooltip_text(item.app)
            meta.pack_start(app_label,True,True,0)
            erase=button(icon='edit-delete-symbolic',callback=lambda key=item.key:self.notifications.remove(key))
            erase.set_tooltip_text('إزالة من قائمة الجزيرة فقط'); meta.pack_end(erase,False,False,0)
            hidden=self.config['notification_private'] and item.key not in self.revealed_notifications
            title=label('محتوى الإشعار مخفي' if hidden else (item.title or 'إشعار'))
            title.set_width_chars(1)
            row.pack_start(title,False,False,0)
            body=label('' if hidden else item.body)
            body.set_width_chars(1); body.set_max_width_chars(48)
            body.set_line_wrap(True); body.set_ellipsize(Pango.EllipsizeMode.NONE)
            row.pack_start(body,False,False,0); body.set_visible(not hidden and bool(item.body))
            actions=Gtk.Box(spacing=5); row.pack_start(actions,False,False,0)
            reveal=None
            if self.config['notification_private']:
                reveal=button('إظهار' if hidden else 'إخفاء',callback=lambda key=item.key:self.reveal_notification(key))
                actions.pack_start(reveal,False,False,0)
            read=button('مقروء' if item.unread else 'تمت المراجعة',callback=lambda key=item.key:self.notifications.mark_read(key))
            read.set_sensitive(item.unread); actions.pack_start(read,False,False,0)
            self.notification_rows.pack_start(row,False,False,0)
            row.show_all(); body.set_visible(not hidden and bool(item.body))
            self.notification_widgets[item.key]=dict(row=row,title=title,body=body,reveal=reveal,read=read,erase=erase)
        self.notification_scroll.set_visible(bool(store.items))
        self.notification_scroll.get_vadjustment().set_value(value)
        if relayout and hasattr(self,'layout_bases') and self.expanded: self.layout_panel()
        if self.window: GLib.idle_add(self.shrink)

    def volume_changed(self,scale):
        if not self.audio_sync:
            if getattr(self,'volume_timer',0): GLib.source_remove(self.volume_timer)
            self.volume_timer=GLib.timeout_add(70,self.commit_volume)
    def commit_volume(self): self.volume_timer=0; self.audio.set_volume(self.scale.get_value()); return False

    def popover(self,anchor):
        pop=Gtk.Popover.new(anchor); pop.set_modal(False); pop.set_position(Gtk.PositionType.BOTTOM)
        box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5); box.set_border_width(10)
        pop.add(box); self.popovers.append(pop)
        def closed(*_):
            if pop in self.popovers: self.popovers.remove(pop)
            pop.destroy(); self.schedule_close()
        pop.connect('closed',closed)
        pop.connect('key-press-event',lambda w,e:(pop.popdown() or True) if e.keyval==Gdk.KEY_Escape else False)
        return pop,box

    def show_island(self):
        was_hidden=self.auto_hidden or not self.window.get_visible()
        self.auto_hidden=False
        # GTK can report stale geometry while an unmapped window is being resized.
        # Set the intended position before mapping instead of reusing that cache.
        if was_hidden: self.last_position=None; self.position()
        self.window.show()

    def activation_bounds(self):
        display=Gdk.Display.get_default()
        rect=display.get_monitor(min(self.config['monitor'],display.get_n_monitors()-1)).get_geometry()
        width,height=self.capsule_size()
        canvas=self.motion_frame.geometry or (width,height)
        left=max(rect.x,min(rect.x+rect.width-canvas[0],rect.x+(rect.width-canvas[0])//2+self.config['offset']))
        return left+(canvas[0]-width)//2,rect.y+self.config['top'],width,height

    def configure_shortcut(self):
        if self.hotkey: self.hotkey.close(); self.hotkey=None
        if self.config['global_shortcut']:
            self.hotkey=Hotkey(self.toggle_visibility)
            if self.hotkey.error: self.status.set_text(self.hotkey.error)

    def toggle_visibility(self):
        if self.busy or self.settings_window or self.location_dialog or self.popovers: return
        if self.auto_hidden or not self.window.get_visible():
            self.show_island(); self.expand(True)
        else:
            # Explicit hiding also works when automatic hiding is disabled.
            self.expand(False)
            self.hide_zone=self.activation_bounds()
            self.auto_hidden=True; self.window.hide()

    def configure_autohide(self):
        if self.autohide_timer:
            GLib.source_remove(self.autohide_timer); self.autohide_timer=0
        if self.config['auto_hide']:
            self.autohide_timer=GLib.timeout_add(150,self.autohide_tick)
            self.schedule_close()
        else:
            self.auto_hidden=False
            self.window_changed()

    def hide_island(self):
        if getattr(self,'closing',False) or not self.config['auto_hide'] or self.expanded or self.motion_tick or self.motion_pending: return False
        if self.busy or self.settings_window or self.location_dialog or self.popovers: return False
        _,x,y=Gdk.Display.get_default().get_default_seat().get_pointer().get_position()
        wx,wy,width,height=self.visible_bounds()
        if wx<=x<wx+width and wy<=y<wy+height or self.droplet.contains(x,y): return False
        self.hide_zone=self.activation_bounds()
        self.auto_hidden=True; self.window.hide()
        return False

    def edge_contains(self,x,y,bounds):
        wx,wy,width,height=bounds
        monitor=self.window.get_display().get_monitor_at_point(wx,wy)
        rect=monitor.get_geometry()
        return wx-12<=x<wx+width+12 and rect.y<=y<rect.y+3

    def autohide_tick(self):
        _,x,y=Gdk.Display.get_default().get_default_seat().get_pointer().get_position()
        if self.auto_hidden:
            if self.config['hide_fullscreen'] and self.windows.fullscreen(): return True
            if self.edge_contains(x,y,self.hide_zone):
                self.show_island(); self.enter(); self.schedule_close()
        elif not self.expanded and not self.close_timer:
            bounds=self.visible_bounds();wx,wy,width,height=bounds
            # The top-edge trigger is outside the native input shape, so it does
            # not generate a leave event when the pointer retreats from that strip.
            if not (wx<=x<wx+width and wy<=y<wy+height) and not self.edge_contains(x,y,bounds):
                self.schedule_close()
        return True

    def setup_desktop(self):
        path=GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP)
        self.desktop_folder=Gio.File.new_for_path(path) if path else None
        self.refresh_desktop()
        if self.desktop_folder:
            try:
                self.desktop_monitor=self.desktop_folder.monitor_directory(Gio.FileMonitorFlags.NONE,None)
                self.desktop_monitor.connect('changed',self.queue_desktop_refresh)
            except GLib.Error: pass

    def queue_desktop_refresh(self,*_):
        if not getattr(self,'desktop_refresh_timer',0):
            self.desktop_refresh_timer=GLib.timeout_add(150,self.refresh_desktop)

    def refresh_desktop(self,*_):
        self.desktop_refresh_timer=0
        if getattr(self,'closing',False): return False
        for child in self.desktop_icons.get_children(): self.desktop_icons.remove(child)
        if self.desktop_folder:
            try:
                entries=[]
                iterator=self.desktop_folder.enumerate_children('standard::name,standard::display-name,standard::icon,standard::is-hidden',Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS,None)
                try:
                    for info in iterator:
                        if not info.get_is_hidden(): entries.append(info)
                finally: iterator.close(None)
                for info in sorted(entries,key=lambda i:i.get_display_name().casefold()):
                    item=self.desktop_folder.get_child(info.get_name())
                    b=button(callback=lambda f=item:self.open_desktop_item(f))
                    icon=info.get_icon()
                    display_name=info.get_display_name()
                    if info.get_name().endswith('.desktop'):
                        # File-manager MIME icons describe the launcher file, not its app.
                        # Read presentation keys only; never execute a launcher to find its icon.
                        try:
                            launcher=GLib.KeyFile()
                            launcher.load_from_file(item.get_path(),GLib.KeyFileFlags.NONE)
                            keys=launcher.get_keys('Desktop Entry')[0]
                            if 'Icon' in keys:
                                name=launcher.get_string('Desktop Entry','Icon').strip()
                                if name:
                                    if os.path.isabs(name): icon=Gio.FileIcon.new(Gio.File.new_for_path(name))
                                    else:
                                        if name.endswith(('.png','.svg','.xpm')): name=name.rsplit('.',1)[0]
                                        icon=Gio.ThemedIcon.new(name)
                            if 'Name' in keys:
                                display_name=launcher.get_locale_string('Desktop Entry','Name',None)
                        except (GLib.Error,TypeError): pass
                    image=Gtk.Image.new_from_gicon(icon,Gtk.IconSize.LARGE_TOOLBAR)
                    image.set_pixel_size(max(14,round(24*getattr(self,'layout_scale',1))))
                    b.set_image(image)
                    b.set_tooltip_text(display_name)
                    b.get_accessible().set_name(display_name)
                    self.desktop_icons.pack_start(b,False,False,0)
            except GLib.Error:
                self.desktop_scroll.set_tooltip_text('تعذرت قراءة مجلد سطح المكتب')
        self.desktop_icons.show_all()
        if self.expanded: self.layout_panel()
        return False

    def open_desktop_item(self,file):
        # Delegate file and launcher handling to the configured system handler.
        try: Gio.AppInfo.launch_default_for_uri(file.get_uri(),None)
        except GLib.Error: self.status.set_text('تعذر فتح العنصر بالتطبيق الافتراضي')

    def output_menu(self):
        pop,box=self.popover(self.outputs)
        for sink in self.audio.sinks:
            box.pack_start(button(sink.get('description',sink['name']),callback=lambda n=sink['name']:(self.audio.output(n),pop.popdown())),False,False,0)
        pop.show_all()

    def network_menu(self):
        n=self.network; pop,box=self.popover(self.netbutton)
        box.pack_start(label(n.label),False,False,0)
        toggle=button('إيقاف Wi-Fi' if n.client and n.client.wireless_get_enabled() else 'تشغيل Wi-Fi',callback=lambda:(n.toggle(),pop.popdown()))
        toggle.set_sensitive(bool(n.wifi and n.client.wireless_hardware_get_enabled())); box.pack_start(toggle,False,False,0)
        if not n.wifi: box.pack_start(label('لا يوجد محول Wi-Fi'),False,False,0)
        scroll=Gtk.ScrolledWindow(); scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC); scroll.set_max_content_height(230); scroll.set_propagate_natural_height(True)
        networks=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=3); scroll.add(networks); box.pack_start(scroll,True,True,0)
        for ap in n.access_points():
            ssid=n.ssid(ap)
            b=button(f'{ssid}   {ap.get_strength()}%',callback=lambda ap=ap:(pop.popdown(),self.connect_network(ap)))
            b.set_sensitive(n.client.wireless_get_enabled()); networks.pack_start(b,False,False,0)
        box.pack_start(button('تحديث قائمة الشبكات',callback=lambda:(n.scan(),pop.popdown())),False,False,0)
        box.pack_start(button('إعدادات الشبكة والمصادقة',callback=lambda:self.external(['nm-connection-editor'])),False,False,0)
        pop.show_all()

    def connect_network(self,ap):
        # Terminal asks for secrets itself; passwords never enter this process or logs.
        argv=['xfce4-terminal','--disable-server','--title=اتصال Wi-Fi','--execute','nmcli','--ask','device','wifi','connect',ap.get_bssid(),'ifname',self.network.wifi.get_iface()]
        self.external(argv)

    def bluetooth_menu(self):
        bt=self.bluez; pop,box=self.popover(self.btbutton)
        powered=bt.adapters and bt.prop(bt.adapters[0],'Powered',False)
        box.pack_start(button('إيقاف Bluetooth' if powered else 'تشغيل Bluetooth',callback=lambda:(bt.toggle(),pop.popdown())),False,False,0)
        devices=[d for d in bt.interfaces('org.bluez.Device1') if bt.prop(d,'Paired',False) or bt.prop(d,'Connected',False)]
        if not devices: box.pack_start(label('لا توجد أجهزة مقترنة'),False,False,0)
        for d in devices:
            connected=bt.prop(d,'Connected',False)
            b=button(f"{bt.prop(d,'Alias','جهاز')} · {'فصل' if connected else 'اتصال'}",callback=lambda d=d,c=connected:(bt.call(d,'Disconnect' if c else 'Connect'),pop.popdown()))
            b.set_sensitive(bool(powered)); box.pack_start(b,False,False,0)
        box.pack_start(button('الإقران وإعدادات Bluetooth',callback=lambda:self.external(['blueman-manager'])),False,False,0)
        if bt.error: box.pack_start(label(bt.error),False,False,0)
        pop.show_all()

    def external(self,argv):
        try: p=subprocess.Popen(argv)
        except OSError as e: self.status.set_text(str(e)); return
        self.hold()
        def wait():
            p.wait(); GLib.idle_add(self.release)
        import threading
        threading.Thread(target=wait,daemon=True).start()

    def settings(self):
        if self.settings_window: self.settings_window.present(); return
        self.expand(True)
        dialog=Gtk.Dialog(title='إعدادات الجزيرة',transient_for=self.window,destroy_with_parent=True)
        dialog.set_default_size(470,570); dialog.add_button('إلغاء',Gtk.ResponseType.CANCEL); dialog.add_button('حفظ',Gtk.ResponseType.OK)
        self.settings_window=dialog
        original_size=(self.config['width'],self.config['height'])
        scroll=Gtk.ScrolledWindow(); scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        dialog.get_content_area().pack_start(scroll,True,True,0)
        grid=Gtk.Grid(column_spacing=16,row_spacing=9,margin=18); scroll.add(grid); fields={}
        names={'monitor':'رقم الشاشة (بدءًا من 0)','top':'المسافة من الأعلى','offset':'الإزاحة الأفقية','width':'عرض اللوحة المفتوحة (بكسل)','height':'ارتفاع اللوحة المفتوحة (بكسل)','opacity':'الشفافية','color':'لون الخلفية','open_delay':'مهلة الفتح (مللي ثانية)','close_delay':'مهلة الإغلاق (مللي ثانية)','animations':'الحركة','liquid_clock':'ساعة القطرة السائلة بجانب الجزيرة','auto_hide':'إخفاء تلقائي وإظهار الكبسولة من الحافة العليا','hover_open':'فتح اللوحة بمرور المؤشر (بدل النقر فقط)','global_shortcut':'تفعيل اختصار Ctrl+Alt+I لإظهار الجزيرة وإخفائها','hide_fullscreen':'إخفاء أثناء ملء الشاشة','all_workspaces':'نوافذ جميع مساحات العمل','show_keyboard':'إظهار اللغة','show_audio':'إظهار الصوت','show_network':'إظهار الشبكة','show_bluetooth':'إظهار Bluetooth','show_battery':'إظهار البطارية','show_temperature':'إظهار حرارة المعالج','notifications_enabled':'استقبال الإشعارات في الجزيرة','notification_private':'إخفاء عنوان ونص الإشعارات'}
        limits={'monitor':(0,max(0,Gdk.Display.get_default().get_n_monitors()-1),1),'top':(0,400,1),'offset':(-4000,4000,1),'width':(320,1600,10),'height':(340,1400,10),'opacity':(0.3,1,0.01),'open_delay':(0,3000,10),'close_delay':(100,5000,10)}
        hint=label('العرض والارتفاع يخصّان اللوحة المفتوحة فقط، وتُصغّر المحتويات معهما. تُقيَّد الأبعاد بمساحة الشاشة. المعاينة مباشرة؛ إلغاء يعيد المقاس السابق.')
        hint.set_line_wrap(True); hint.set_max_width_chars(45)
        grid.attach(hint,0,len(names),2,1)
        self.settings_fields=fields
        for row,(key,text) in enumerate(names.items()):
            value=self.config[key]; grid.attach(label(text),0,row,1,1)
            if type(value) is bool:
                widget=Gtk.Switch(); widget.set_active(value); widget.set_halign(Gtk.Align.END)
            elif key=='color':
                widget=Gtk.ColorButton(); rgba=Gdk.RGBA(); rgba.parse(value); widget.set_rgba(rgba)
            else:
                widget=Gtk.SpinButton.new_with_range(*limits[key]); widget.set_value(value)
                if key=='opacity': widget.set_digits(2)
            fields[key]=widget; grid.attach(widget,1,row,1,1)
        def preview_size(*_):
            self.config.data['width']=fields['width'].get_value_as_int()
            self.config.data['height']=fields['height'].get_value_as_int()
            self.layout_panel()
        for key in ('width','height'): fields[key].connect('value-changed',preview_size)
        dialog.connect('key-press-event',lambda w,e:(dialog.response(Gtk.ResponseType.CANCEL) or True) if e.keyval==Gdk.KEY_Escape else False)
        def response(d,result):
            if result==Gtk.ResponseType.OK:
                for key,widget in fields.items():
                    if isinstance(widget,Gtk.Switch): value=widget.get_active()
                    elif isinstance(widget,Gtk.ColorButton):
                        c=widget.get_rgba(); value='#{:02x}{:02x}{:02x}'.format(round(c.red*255),round(c.green*255),round(c.blue*255))
                    else: value=widget.get_value() if key=='opacity' else widget.get_value_as_int()
                    self.config.data[key]=value
                try: self.config.save(); self.status.set_text('تم حفظ الإعدادات')
                except OSError: self.status.set_text('تعذر حفظ الإعدادات')
                self.revealed_notifications.clear()
                self.notifications.set_enabled(self.config['notifications_enabled'])
                self.update_notifications()
                self.apply_style(); self.update(); self.window_changed(); self.expand(self.expanded)
            if result!=Gtk.ResponseType.OK:
                self.config.data['width'],self.config.data['height']=original_size
                self.layout_panel()
            self.settings_window=None; d.destroy(); self.configure_autohide(); self.configure_shortcut(); self.schedule_close()
        dialog.connect('response',response); dialog.show_all(); dialog.present()

    def shutdown_app(self,*_):
        self.closing=True
        if self.motion_tick: self.window.remove_tick_callback(self.motion_tick); self.motion_tick=0
        for name in ('clock_timer','weather_timer','autohide_timer','desktop_refresh_timer','motion_pending','temperature_timer'):
            timer=getattr(self,name,0)
            if timer: GLib.source_remove(timer); setattr(self,name,0)
        if self.hotkey: self.hotkey.close(); self.hotkey=None
        if getattr(self,'droplet',None): self.droplet.destroy()
        if self.desktop_monitor: self.desktop_monitor.cancel()
        if hasattr(self,'notifications'): self.notifications.close()
        if hasattr(self,'audio'): self.audio.close()
        if hasattr(self,'windows'):
            for child in self.apps.get_children(): self.apps.remove(child)
            self.windows.close()
        if self.window: self.window.destroy()
        import gc
        gc.collect()
        # Keep libwnck global screen alive until process exit: Python wrappers may
        # still reference windows during GI finalization.


def main():
    if os.environ.get('XDG_SESSION_TYPE')=='wayland':
        print('Floating Island requires an X11 session.',file=sys.stderr); return 1
    return Island().run(sys.argv)

if __name__=='__main__': sys.exit(main())
