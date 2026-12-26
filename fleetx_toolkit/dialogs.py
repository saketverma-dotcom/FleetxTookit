"""Message boxes and file pickers used by the run code.

They answer the calls the run code already made (showinfo, askyesno,
askopenfilename...), so it did not have to change.
"""
from PySide6.QtWidgets import QApplication, QFileDialog


class messagebox:
    window = None

    @classmethod
    def _parent(cls):
        return QApplication.activeModalWidget() or cls.window

    @classmethod
    def _show(cls, title, text, yes="OK", no=None):
        from .qt.widgets import Ask
        return Ask(cls._parent(), title, text, yes, no).exec() == 1

    @classmethod
    def showinfo(cls, title, text, **_):
        cls._show(title, text)

    showerror = showwarning = showinfo

    @classmethod
    def askyesno(cls, title, text, **_):
        return cls._show(title, text, "Yes", "No")


class filedialog:

    @staticmethod
    def _filter(types):
        return ";;".join(f"{n} ({p})" for n, p in types or [("All files", "*")])

    @classmethod
    def askopenfilename(cls, filetypes=None, title="Choose a file", **_):
        return QFileDialog.getOpenFileName(messagebox._parent(), title, "",
                                           cls._filter(filetypes))[0]

    @classmethod
    def asksaveasfilename(cls, filetypes=None, title="Save as", initialfile="",
                          defaultextension="", **_):
        path = QFileDialog.getSaveFileName(messagebox._parent(), title, initialfile,
                                           cls._filter(filetypes))[0]
        if path and defaultextension and "." not in path.replace("\\", "/").rsplit("/", 1)[-1]:
            path += defaultextension
        return path
