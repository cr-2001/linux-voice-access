== session ==
XDG_SESSION_TYPE=x11
loginctl: session not found
== desktop ==
fedora
KDE: qdbus KWin unavailable
== injection tooling (dnf presence only) ==
xdotool    /usr/bin/xdotool
xclip      NOT INSTALLED
kdotool    NOT INSTALLED
wtype      NOT INSTALLED
ydotool    NOT INSTALLED
== pipewire / mic ==
 ├─ Sources:
 │  *   75. USB Microphone Analog Stereo        [vol: 0.71]
 │      94. HD Audio Controller Analog Stereo [vol: 1.00 MUTED]
 │  
 ├─ Filters:
 │  
 └─ Streams:
        76. Firefox                                                     
             77. output_FL       > ALC897 Analog:playback_FL	[init]
             78. output_FR       > ALC897 Analog:playback_FR	[init]
       112. mpv                                                         
             85. output_FL       > ALC897 Analog:playback_FL	[init]
             99. output_FR       > ALC897 Analog:playback_FR	[init]

 ├─ Sources:
 │  
 ├─ Filters:
 │  
 └─ Streams:

== kde global shortcuts file ==
-rw-------. 1 user user 16329 Nov 16 22:57 /home/user/.config/kglobalshortcutsrc
== AT-SPI ==
atspi registry: not running
QT_ACCESSIBILITY=unset QT_LINUX_ACCESSIBILITY_ALWAYS_ON=unset
pyatspi: OK (system python3)
== uinput (Wayland appendix / ydotool readiness) ==
crw-rw----+ 1 root root 10, 223 Nov 16 18:26 /dev/uinput
groups: user wheel wireshark
== python ==
python3 -> Python 3.14.10
python3.14 -> Python 3.14.10
== offload disk ==
Filesystem                                             Size  Used Avail Use% Mounted on
/dev/mapper/luks-<uuid>                                         938G  427G  464G  48% /run/media/user/offload
