"""Native GTK checks; synthetic desktop folder, no user files opened or saved."""
import ctypes as C
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from island.app import Island
from gi.repository import Gtk, GLib, Gio

def spin(seconds=.4):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        while Gtk.events_pending(): Gtk.main_iteration_do(False)
        time.sleep(.005)

app=Island(); app.set_application_id('io.github.floatingisland.TestDesktop'); app.config.data.update(notifications_enabled=False,weather_location='',auto_hide=False,animations=False,hover_open=False,global_shortcut=False)
app.register(None); app.activate(); spin()
x=C.CDLL('libX11.so.6'); xt=C.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=C.c_void_p; d=x.XOpenDisplay(None)
x.XFlush.argtypes=[C.c_void_p]
xt.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
def move(px,py):
    xt.XTestFakeMotionEvent(d,-1,px,py,0); x.XFlush(d); spin()
move(5,700)
app.config.data['auto_hide']=True; app.configure_autohide(); spin(1.3)
assert app.auto_hidden and not app.window.get_visible(), 'hide after pointer leaves'
wx,wy,w,h=app.hide_zone
move(wx+w//2,20); spin(.5)
assert app.auto_hidden, 'browser tab row does not reveal hidden island'
move(wx+w//2,0); spin(.5)
assert app.window.get_visible() and not app.expanded, 'edge reveals capsule only'
app.settings(); move(5,700); spin(1.2)
assert app.window.get_visible(), 'settings prevent hiding'
app.settings_window.response(Gtk.ResponseType.CANCEL); spin(1.3)
assert app.auto_hidden, 'hide after settings close'
app.config.data['auto_hide']=False; app.configure_autohide(); spin()
assert app.window.get_visible() and not app.auto_hidden, 'disable restores island'
app.expand(True)
with tempfile.TemporaryDirectory() as directory:
    folder=Path(directory); (folder/'sample.txt').write_text('test'); (folder/'Folder').mkdir(); (folder/'.hidden').touch()
    if app.desktop_monitor: app.desktop_monitor.cancel()
    with patch.object(GLib,'get_user_special_dir',return_value=directory): app.setup_desktop()
    spin(); rows=app.desktop_icons
    assert len(rows.get_children())==2, 'desktop files and folders, hidden excluded'
    assert all(b.get_label() is None and b.get_image() for b in rows.get_children()), 'icons without visible names'
    assert rows.get_orientation()==Gtk.Orientation.HORIZONTAL, 'single horizontal row'
    (folder/'added.txt').touch(); spin(.8)
    assert len(rows.get_children())==3, 'directory changes refresh icons'
    with patch('island.app.Gio.AppInfo.launch_default_for_uri') as launch:
        rows.get_children()[0].clicked(); spin()
        assert launch.call_count==1, 'click uses system file handler'
    # Launcher icons must come from Icon=, not application/x-desktop's gear.
    themed=folder/'Themed.desktop'
    themed.write_text('[Desktop Entry]\nType=Application\nName=Demo Browser\nExec=/usr/bin/true\nIcon=web-browser\n')
    svg=folder/'.fixture.svg'
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><rect width="24" height="24" fill="blue"/></svg>')
    (folder/'Absolute.desktop').write_text(f'[Desktop Entry]\nType=Application\nName=Demo Custom\nExec=/usr/bin/true\nIcon={svg}\n')
    spin(.8)
    buttons={b.get_tooltip_text():b for b in rows.get_children()}
    themed_icon=buttons['Demo Browser'].get_image().get_gicon()[0]
    custom_icon=buttons['Demo Custom'].get_image().get_gicon()[0]
    assert isinstance(themed_icon,Gio.ThemedIcon) and 'web-browser' in themed_icon.get_names(), 'launcher themed app icon'
    assert isinstance(custom_icon,Gio.FileIcon) and custom_icon.get_file().get_path()==str(svg), 'launcher absolute image icon'
    theme=Gtk.IconTheme.get_default()
    assert theme.lookup_by_gicon(themed_icon,24,0).load_icon(), 'theme icon actually renders'
    assert theme.lookup_by_gicon(custom_icon,24,0).load_icon(), 'custom SVG actually renders'
    for n in range(30): (folder/f'file-{n}.txt').touch()
    app.config.data.update(width=320,height=340); app.expand(True); spin(1)
    assert len(rows.get_children())==35, 'all desktop icons retained'
    assert app.window.get_size().width<=322, 'many icons do not widen panel'
    positions=[b.get_allocation().y for b in rows.get_children()]
    assert len(set(positions))==1, 'icons stay on one line'
app.shutdown_app()
print('PASS: auto-hide, pointer reveal, settings guard, disable, desktop icons, live refresh, open handler')
