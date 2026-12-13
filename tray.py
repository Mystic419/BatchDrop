"""Windows notification area integration on Tk's existing message loop."""
from contextlib import suppress
from collections import deque
from pathlib import Path
import tempfile

try:
    import win32gui as gui
    import win32con as win
except ImportError:
    gui = None


def attach(root, image, dispatch):
    if gui is None:
        return None
    tray = Tray(root, dispatch)
    try:
        tray.start(image)
        return tray
    except (OSError, gui.error, ValueError, RuntimeError):
        tray.close()
        return None


class Tray:
    def __init__(self, root, dispatch):
        self.root = root
        self.dispatch = dispatch
        self.hwnd = self.icon = self.atom = None
        self.tip = "BatchDrop"
        self.lines = ()
        self.actions = ()
        self.pending = deque()
        self.timer = None
        self.name = f"BatchDropTray_{id(self)}"

    def start(self, image):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/"BatchDrop.ico"
            image.save(file, sizes=[(16,16),(24,24),(32,32),(48,48)])
            self.icon = gui.LoadImage(0,str(file),win.IMAGE_ICON,32,32,win.LR_LOADFROMFILE)
        self.callback = win.WM_APP + 17
        restart = gui.RegisterWindowMessage("TaskbarCreated")
        cls = gui.WNDCLASS()
        cls.hInstance = self.instance = gui.GetModuleHandle(None)
        cls.lpszClassName = self.name
        cls.lpfnWndProc = {self.callback:self.event, restart:self.restart}
        self.atom = gui.RegisterClass(cls)
        self.hwnd = gui.CreateWindow(self.atom,self.name,0,0,0,0,0,0,0,self.instance,None)
        self.add()
        self.timer = self.root.after(200,self.drain)

    def add(self):
        flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP
        gui.Shell_NotifyIcon(gui.NIM_ADD,(self.hwnd,1,flags,self.callback,self.icon,self.tip))

    def later(self, action):
        # Native window procedures can run inside Tcl's message dispatch.
        # Never enter Tk from a WndProc, even on the UI thread.
        self.pending.append(action)

    def drain(self):
        self.timer = None
        try:
            while self.hwnd and self.pending:
                self.dispatch(self.pending.popleft())
        finally:
            if self.hwnd:
                self.timer = self.root.after(200,self.drain)

    def restart(self, *_):
        if self.hwnd:
            try:
                self.add()
            except gui.error:
                self.later("unavailable")
        return 0

    def event(self, hwnd, message, icon_id, event):
        if event in (win.WM_LBUTTONUP, win.WM_USER+5):  # NIN_BALLOONUSERCLICK
            self.later("open")
        elif event in (win.WM_RBUTTONUP, win.WM_CONTEXTMENU):
            self.later("menu")
        return 0

    def menu(self):
        try:
            self.show_menu()
        except gui.error:
            self.later("open")

    def show_menu(self):
        menu = gui.CreatePopupMenu()
        try:
            for line in self.lines:
                gui.AppendMenu(menu,win.MF_GRAYED,0,line)
            gui.AppendMenu(menu,win.MF_SEPARATOR,0,"")
            for index, (_,label) in enumerate(self.actions,1):
                gui.AppendMenu(menu,win.MF_STRING,index,label)
            x,y = gui.GetCursorPos()
            with suppress(gui.error):
                gui.SetForegroundWindow(self.hwnd)
            chosen = gui.TrackPopupMenu(menu,win.TPM_RIGHTBUTTON|win.TPM_RETURNCMD,x,y,0,self.hwnd,None)
            gui.PostMessage(self.hwnd,win.WM_NULL,0,0)
            if chosen:
                self.later(self.actions[chosen-1][0])
        finally:
            gui.DestroyMenu(menu)

    def update(self, lines, actions, force=False):
        self.lines, self.actions = lines, actions
        tip = ("BatchDrop\n"+"\n".join(lines))[:127]
        if force or tip != self.tip:
            self.tip = tip
            try:
                gui.Shell_NotifyIcon(gui.NIM_MODIFY,(self.hwnd,1,gui.NIF_TIP,0,0,tip))
            except gui.error:
                try:
                    self.add()
                except gui.error:
                    self.later("unavailable")
                    return False
        return True

    def notify(self, title, body, warning=False):
        flag = gui.NIIF_WARNING if warning else gui.NIIF_INFO
        with suppress(gui.error):
            gui.Shell_NotifyIcon(gui.NIM_MODIFY,(self.hwnd,1,gui.NIF_INFO,0,0,"",
                                                 body[:255],3000,title[:63],flag))

    def close(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.pending.clear()
        if self.hwnd:
            with suppress(gui.error):
                gui.Shell_NotifyIcon(gui.NIM_DELETE,(self.hwnd,1))
            with suppress(gui.error):
                gui.DestroyWindow(self.hwnd)
            self.hwnd = None
        if self.atom:
            with suppress(gui.error):
                gui.UnregisterClass(self.name,self.instance)
            self.atom = None
        if self.icon:
            with suppress(gui.error):
                gui.DestroyIcon(self.icon)
            self.icon = None
