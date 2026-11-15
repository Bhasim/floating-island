#!/usr/bin/python3
"""Opt-in live check. Sends one synthetic notification through the system daemon."""
import argparse
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from island.notifications import Notifications, NAME, PATH
from gi.repository import Gio,GLib

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--send-test',action='store_true',help='Send one visible synthetic test notification')
args=parser.parse_args()
if not args.send_test: parser.error('Use --send-test to authorize a visible system test notification.')

monitor=Notifications()
def wait_for(predicate):
    end=time.monotonic()+5
    while time.monotonic()<end:
        while GLib.MainContext.default().pending(): GLib.MainContext.default().iteration(False)
        if predicate(): return
        time.sleep(.01)
    raise RuntimeError('Notification check timed out')
try:
    wait_for(lambda:monitor.available or bool(monitor.error))
    if not monitor.available: raise RuntimeError(monitor.error)
    conn=Gio.bus_get_sync(Gio.BusType.SESSION,None)
    def owner():
        return conn.call_sync('org.freedesktop.DBus','/org/freedesktop/DBus','org.freedesktop.DBus','GetNameOwner',GLib.Variant('(s)',(NAME,)),None,Gio.DBusCallFlags.NONE,2000,None).unpack()[0]
    before=owner();result=[]
    def done(client,res): result.append(client.call_finish(res).unpack()[0])
    conn.call(NAME,PATH,NAME,'Notify',GLib.Variant('(susssasa{sv}i)',('Floating Island Test',0,'dialog-information','اختبار إشعارات الجزيرة','رسالة اختبار فقط؛ يمكنك تجاهلها.',[],{},1800)),None,Gio.DBusCallFlags.NONE,2000,None,done)
    wait_for(lambda:bool(result) and any(item.app=='Floating Island Test' for item in monitor.store.items.values()))
    assert owner()==before
    item=next(item for item in monitor.store.items.values() if item.app=='Floating Island Test')
    assert item.title=='اختبار إشعارات الجزيرة' and item.unread
    monitor.clear()
    assert owner()==before
    print('PASS live notification captured; system daemon owner unchanged; local history cleared.')
finally: monitor.close()
