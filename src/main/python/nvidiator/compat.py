# Nvidiator Android: lenient stand-ins for the NVDA and Windows modules add-ons import.
#
# NVDA add-ons often import modules that only exist on Windows (wx, gui, winUser, braille, ...).
# One missing import used to turn the whole add-on off. With this layer the import works, so the
# parts of the add-on that only need speech, sounds, events and scripts can still run. Anything
# that really needs Windows does nothing: a call into a stand-in is a quiet no-op, and the first
# time an add-on makes one, its name is kept so the Add-on Store can say "this part does nothing
# on Android".
#
# The stand-ins are handed to code that lives inside an add-on's folder. Nvidiator's own code
# and Python's standard library do not get them, so `import msvcrt` in library code still fails
# the way it should on Android. (A few names such as wx are registered up front; nothing in
# Nvidiator imports them.)
#
# Part of Nvidiator Android, an unofficial port of NVDA to Android.
# Not affiliated with NV Access. Covered by the GNU General Public License, version 2.

import importlib
import importlib.abc
import importlib.machinery
import os
import sys
import threading
import ctypes
import types

from nvidiator import trace

#: Folders that hold installed add-ons. Set by addonHandler.
_roots: list = []
#: add-on folder name -> set of dotted names of stand-ins it called
_used: dict = {}
_MAX_NOTES = 40
_installed = False


_homeDir = ""


def _setAddonHome(path: str) -> None:
	"""Give add-on code the Windows-style folders it asks the environment for. APPDATA and the
	rest point into a writable folder next to the add-ons, so settings and data files land in
	a real place instead of raising KeyError."""
	global _homeDir
	data = os.path.join(path, "addonData")
	try:
		os.makedirs(data, exist_ok=True)
		tmp = os.path.join(data, "tmp")
		os.makedirs(tmp, exist_ok=True)
	except OSError:
		return
	_homeDir = data
	for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOMEPATH", "ALLUSERSPROFILE",
			"COMMONPROGRAMFILES", "APPDIR"):
		os.environ.setdefault(name, data)
	# HOME must be forced: add-on config (config.conf's settings file) is stored under
	# HOME, and a leftover or bogus HOME silently throws every save away.
	os.environ["HOME"] = data
	for name in ("TEMP", "TMP"):
		os.environ.setdefault(name, tmp)
	for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE"):
		os.environ.setdefault(name, os.path.join(data, "win"))
		os.environ[name] = os.environ[name] if os.environ[name] else os.path.join(data, "win")


def setAddonsDir(path) -> None:
	_roots[:] = [os.path.realpath(path)] if path else []
	if path:
		_setAddonHome(os.path.dirname(os.path.realpath(path)) or os.path.realpath(path))


def _addonOfPath(path: str):
	"""The add-on folder name that a source file belongs to, or None."""
	if not path or not _roots:
		return None
	try:
		real = os.path.realpath(path)
	except (OSError, ValueError):
		return None
	for root in _roots:
		prefix = root + os.sep
		if real.startswith(prefix):
			rest = real[len(prefix):]
			return rest.split(os.sep, 1)[0] or None
	return None


def _callerAddon(depth: int = 2):
	"""The add-on whose code is calling, found by walking up the stack, skipping Python's import
	machinery. None when the caller is Nvidiator's own code or the standard library."""
	try:
		f = sys._getframe(depth)
	except ValueError:
		return None
	for _ in range(30):
		if f is None:
			return None
		name = f.f_code.co_filename
		if name.startswith("<frozen importlib") or os.sep + "importlib" + os.sep in name:
			f = f.f_back
			continue
		if name == __file__:
			f = f.f_back
			continue
		return _addonOfPath(name)
	return None


def unsupportedFor(addonName: str) -> list:
	"""Dotted names of the stand-ins this add-on has called, for the Add-on Store."""
	out = sorted(_used.get(addonName, ()))
	trace.mark("COMPAT-REPORT", "store", addon=addonName, count=len(out), notes="; ".join(out))
	return out


def forget(addonName: str) -> None:
	_used.pop(addonName, None)


def _note(path: str) -> None:
	addon = _callerAddon(3)
	if not addon:
		trace.mark("COMPAT-NOTE", "dropped", path=path, why="caller is not add-on code")
		return
	clean = path.replace("()", "").replace("[]", "")
	notes = _used.setdefault(addon, set())
	if clean not in notes and len(notes) < _MAX_NOTES:
		notes.add(clean)
		trace.mark("COMPAT-NOTE", "recorded", addon=addon, path=clean)
	else:
		trace.mark("COMPAT-NOTE", "skipped", addon=addon, path=clean,
			why="already noted" if clean in notes else "limit %d reached" % _MAX_NOTES)
		try:
			from logHandler import log

			log.info("Add-on %s used %s, which does nothing on Android" % (addon, clean))
		except Exception:
			pass


# --- the stand-in object ---------------------------------------------------------------------


from nvidiator.metas import SIPABCMeta as _SIPABCMeta


class _StubBase(metaclass=_SIPABCMeta):
	"""What a class such as wx.Dialog or gui.SettingsPanel becomes when an add-on subclasses it."""

	def __init__(self, *args, **kwargs):
		pass

	def __getattr__(self, name):
		if name.startswith("__") and name.endswith("__"):
			raise AttributeError(name)
		return Stub("%s.%s" % (type(self).__name__, name))

	def __bool__(self):
		return True


_stubClasses = {}


def _sanitizeStubName(path):
	"""A stub path as a valid, readable class name: braille.BrailleDisplayGesture ->
	braille_BrailleDisplayGesture_stub."""
	name = "".join((c if (c.isalnum() or c == "_") else "_") for c in path)
	return name + "_stub"


class Stub:
	"""Stands in for anything Android does not have. Every attribute, call, index, operator and
	subclassing attempt works and does nothing. It is false, empty and zero, and its text is empty,
	so it never makes Nvidiator say something strange."""

	__slots__ = ("_path",)

	def __init__(self, path):
		object.__setattr__(self, "_path", path)

	def __getattr__(self, name):
		if name.startswith("__") and name.endswith("__"):
			# Module-ish dunders used in diagnostics ("{x.__file__!r}") answer as plain text
			# instead of an error; the real protocols stay absent.
			if name in ("__file__", "__name__", "__module__", "__qualname__"):
				return self._path
			raise AttributeError(name)
		return Stub(self._path + "." + name)

	def __setattr__(self, name, value):
		pass

	def __delattr__(self, name):
		pass

	def __call__(self, *args, **kwargs):
		trace.mark("COMPAT-STUB", "called", path=self._path)
		_note(self._path)
		return Stub(self._path + "()")

	def __fspath__(self):
		# os.path.join(stub, "file") and friends get the add-on data folder, so a stub passed
		# where a path is expected still ends up somewhere writable.
		return _homeDir

	def __mro_entries__(self, bases):
		# Subclassing a stand-in gives a real class with _StubBase behaviour. Each stand-in
		# path maps to its own subclass (cached, so the same attribute used twice stays the
		# same class): two different stub bases must not both collapse to _StubBase itself,
		# or "class A(braille.BrailleDisplayGesture, brailleInput.BrailleInputGesture)"
		# would be a duplicate base class instead of a valid MRO.
		cls = _stubClasses.get(self._path)
		if cls is None:
			cls = _SIPABCMeta(_sanitizeStubName(self._path), (_StubBase,),
				{"__module__": "nvidiator.compat", "_stubPath": self._path})
			_stubClasses[self._path] = cls
		return (cls,)

	def __getitem__(self, key):
		return Stub(self._path + "[]")

	def __setitem__(self, key, value):
		pass

	def __delitem__(self, key):
		pass

	def __iter__(self):
		return iter(())

	def __len__(self):
		return 0

	def __contains__(self, item):
		return False

	def __bool__(self):
		return False

	def __int__(self):
		return 0

	__index__ = __int__

	def __float__(self):
		return 0.0

	def __str__(self):
		return ""

	def __repr__(self):
		return "<%s: does nothing on Android>" % self._path

	def __hash__(self):
		return id(self)

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		return False

	def __instancecheck__(self, obj):
		return False

	def __subclasscheck__(self, cls):
		return False

	def __eq__(self, other):
		return self is other

	def __ne__(self, other):
		return self is not other

	def __lt__(self, other):
		return False

	__le__ = __gt__ = __ge__ = __lt__

	# wx style flags (wx.OK | wx.CANCEL) and plain arithmetic give the stand-in back.
	def _same(self, *args):
		return self

	__or__ = __ror__ = __and__ = __rand__ = __xor__ = __rxor__ = _same
	__add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = _same
	__truediv__ = __rtruediv__ = __floordiv__ = __mod__ = __neg__ = __invert__ = _same
	__lshift__ = __rshift__ = _same


# --- lenient modules ---------------------------------------------------------------------------

#: Module names that never exist on Android. Add-on code importing them gets a lenient module.
#: wx and gui are real modules now (the dialog bridge), so they are not in this list: the store
#: must count them as working, not as a part that does nothing.
_LENIENT_ROOTS = frozenset(
	"""
	
	brailleViewer brailleDisplayDrivers visionEnhancementProviders winAPI winInputHooks winConsoleHandler comInterfaces nvdaBuiltin updateCheck installer win32com win32service pythoncom wmi msvcrt _winreg _winapi speechExtension pycaw avc_pycaw pyaudiowpatch _portaudio _portaudiowpatch recorder_backend serial miniupnpc annotationlib StringIO louis louisHelper test
	
	""".split()
)

#: Packages Nvidiator has in part. A submodule it lacks (speech.priorities, NVDAObjects.behaviors)
#: is lenient too, for add-on code.
_LENIENT_SUBMODULES = frozenset(
	["speech", "NVDAObjects", "utils", "controlTypes", "extensionPoints", "config", "languageHandler"]
)


class LenientModule(types.ModuleType):
	"""A module whose missing names are stand-ins - every one of them, including dunder-ish
	names an add-on imports (a bundled fake numpy's __config__ does `from x import
	__cpu_features__`). The import machinery's real per-module dunders (__name__, __file__,
	__spec__, ...) are in the module dict, so they never reach here, and a Stub iterates as
	empty, so even a stray "for x in module" cannot crash."""

	def __getattr__(self, name):
		if name == "__all__":
			# A stand-in module exports nothing. This must be a real empty list: CPython's
			# "import *" walks __all__ by index and a Stub would answer every index forever.
			empty = []
			self.__dict__[name] = empty
			return empty
		stub = Stub(self.__name__ + "." + name)
		self.__dict__[name] = stub
		return stub


class _AddonLeniency(types.ModuleType):
	"""Swapped in as the class of a module Nvidiator really has (ui, api, speech, ...), so that a
	name it lacks gives add-on code a stand-in instead of an error. Nvidiator's own code still gets
	the normal AttributeError."""

	def __getattr__(self, name):
		if name.startswith("__") and name.endswith("__"):
			raise AttributeError(name)
		if _callerAddon(2):
			return Stub(self.__name__ + "." + name)
		raise AttributeError("module %r has no attribute %r" % (self.__name__, name))

	def __delattr__(self, name):
		if not dict.__contains__(self.__dict__, name):
			# An add-on clearing a global it may never have set: nothing to remove.
			return
		dict.__delitem__(self.__dict__, name)


_CTYPES_WINDOWS = frozenset(
	"windll oledll WinDLL OleDLL WinError FormatError GetLastError get_last_error set_last_error HRESULT "
	"WINFUNCTYPE PYFUNCTYPE wintypes LibraryLoader".split()
)


class _WinUser32:
	"""user32 as clipboard add-ons use it, really. The clipboard trio is real: clearing
	the clipboard clears the Android clipboard through the service, reading it reads the
	service's mirror. Unrelated user32 functions answer 0, the way Windows answers FALSE
	for something that is not available."""

	@staticmethod
	def OpenClipboard(hwndOwner=0):
		return True

	@staticmethod
	def CloseClipboard():
		return True

	@staticmethod
	def EmptyClipboard():
		from nvidiator import androidApi

		androidApi.copyToClip("")
		return True

	@staticmethod
	def IsClipboardFormatAvailable(fmt=0):
		from nvidiator import androidApi

		return bool(androidApi.getClipData())

	@staticmethod
	def GetClipboardData(fmt=0):
		from nvidiator import androidApi

		return androidApi.getClipData() or None

	def __getattr__(self, name):
		def _false(*args, **kwargs):
			return 0
		return _false


class _WinLib:
	"""One Windows DLL as add-on code loads it: windll.user32 gives the real clipboard
	functions; every other library and function answers honestly that it did nothing."""

	def __init__(self, name):
		self._name = name

	def __getattr__(self, func):
		low = str(self._name).lower().replace(".dll", "")
		if low == "user32":
			if func in ("OpenClipboard", "CloseClipboard", "EmptyClipboard", "IsClipboardFormatAvailable", "GetClipboardData"):
				trace.mark("COMPAT-SHIM", "served", lib=self._name, func=func, by="clipboard")
				return getattr(_WinUser32(), func)
		try:
			from nvidiator import winApi

			real = None
			if low in ("kernel32", "kernelbase"):
				real = winApi.kernel32Function(func)
			elif low == "user32":
				real = winApi.user32Function(func)
			elif low == "winmm":
				real = winApi.winmmFunction(func)
			elif low == "shell32":
				real = winApi.shell32Function(func)
			elif low == "powrprof":
				real = winApi.powrprofFunction(func)
			if real is not None:
				trace.mark("COMPAT-SHIM", "served", lib=self._name, func=func, by="winApi")
				return real
		except Exception:
			pass
		if low == "user32":
			v = getattr(_WinUser32(), func, None)
			if v is not None:
				trace.mark("COMPAT-SHIM", "served", lib=self._name, func=func, by="_WinUser32")
				return v
		trace.mark("COMPAT-MISS", "no-op", lib=self._name, func=func)
		_note("ctypes.windll.%s.%s" % (self._name, func))

		def _nothing(*args, **kwargs):
			return 0
		return _nothing


class _WindLLs:
	"""ctypes.windll (and oledll): attribute access loads the named library."""

	def __getattr__(self, lib):
		return _WinLib(lib)

	def __getitem__(self, lib):
		# windll["bthprops.cpl"]: the same load, by name - libraries whose names are not
		# valid Python identifiers can only be reached this way.
		return _WinLib(lib)


def _ctypesWinError(code=0, *args):
	raise OSError(int(code or 0), "Windows error")


class _CtypesForAddons(types.ModuleType):
	"""ctypes on Android has no Windows parts. Add-on code gets stand-ins for them; other code
	still sees the truth, because libraries use `hasattr(ctypes, 'windll')` to detect Windows.
	What a phone can really do is real: windll.user32's clipboard functions clear and read the
	Android clipboard, and WinError raises the error add-ons expect."""

	def __getattr__(self, name):
		if name in ("windll", "oledll") and _callerAddon(2):
			return _WindLLs()
		if name == "WinError" and _callerAddon(2):
			return _ctypesWinError
		if name == "wintypes":
			from nvidiator import wintypesAndroid as _wt
			return _wt
		if name in _CTYPES_WINDOWS and _callerAddon(2):
			return Stub("ctypes." + name)
		raise AttributeError("module 'ctypes' has no attribute %r" % name)


class _Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
	"""Last on sys.meta_path: only used when a real import found nothing."""

	def find_spec(self, fullname, path=None, target=None):
		root, _dot, _rest = fullname.partition(".")
		if root in _LENIENT_ROOTS or (_dot and root in _LENIENT_SUBMODULES and path is not None):
			if not _callerAddon(2):
				return None
			return importlib.machinery.ModuleSpec(fullname, self, is_package=True)
		# Anything else a real import could not find is a stand-in too, as long as the import
		# comes from add-on code: add-ons then load no matter which extra library they want,
		# while Nvidiator's own mistakes still raise.
		if _callerAddon(2):
			return importlib.machinery.ModuleSpec(fullname, self, is_package=True)
		return None

	def create_module(self, spec):
		trace.mark("COMPAT-IMP", "lenient module", module=spec.name, addon=_callerAddon(2) or "-")
		_note(spec.name)
		return LenientModule(spec.name)

	def exec_module(self, module):
		module.__path__ = []
		# hasattr() lies here: LenientModule.__getattr__ caches a Stub into the module
		# dict, so the check must look at the dict itself.
		if module.__name__ == "globalCommands" and "commands" not in module.__dict__:
			module.commands = _CommandsHost()
		if module.__name__ == "comtypes" and "GUID" not in module.__dict__:
			module.GUID = _RealGuidStructure
		if module.__name__ == "gui" and "blockAction" not in module.__dict__:
			module.blockAction = _BlockAction()
		if module.__name__ == "win32clipboard":
			module.CF_TEXT = 1
			module.CF_UNICODETEXT = 13
			module.OpenClipboard = _WinUser32.OpenClipboard
			module.CloseClipboard = _WinUser32.CloseClipboard
			module.EmptyClipboard = _WinUser32.EmptyClipboard
			module.IsClipboardFormatAvailable = _WinUser32.IsClipboardFormatAvailable
			module.GetClipboardData = _WinUser32.GetClipboardData
			module.SetClipboardData = lambda fmt, data: _WinLib("user32").SetClipboardData(fmt, data)
		if module.__name__ == "shlobj":
			module.CSIDL_APPDATA = 0x001a
			module.CSIDL_LOCAL_APPDATA = 0x001c
			module.CSIDL_PERSONAL = 0x0005
			module.SHGetFolderPath = lambda hwnd, csidl: os.environ.get("APPDATA", _homeDir or "/tmp")
			module.SHGetKnownFolderPath = lambda fid: os.environ.get("APPDATA", _homeDir or "/tmp")


class _CryptodomeFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
	"""TeleNVDA and friends bundle the Windows build of PyCryptodome and put it on
	sys.path themselves; its compiled cores cannot exist on this kernel. This finder
	sits in front of the path search and answers the Cryptodome import tree with the
	pure-Python AES in nvidiator._crypto, so the add-on speaks its real protocol with
	its real key material instead of failing to load."""

	_PACKAGES = frozenset(["Cipher", "Util", "Hash", "Protocol", "PublicKey", "Math", "Random"])

	def find_spec(self, fullname, path=None, target=None):
		if fullname == "Cryptodome":
			return importlib.machinery.ModuleSpec(fullname, self, is_package=True)
		if fullname.startswith("Cryptodome."):
			isPkg = fullname.rpartition(".")[2] in self._PACKAGES
			return importlib.machinery.ModuleSpec(fullname, self, is_package=isPkg)
		return None

	def create_module(self, spec):
		return None  # real module object, so sys.modules works normally

	def exec_module(self, module):
		name = module.__name__
		if name == "Cryptodome":
			module.__version__ = "nvidiator-android-pure-python"
			module.__path__ = []
			_note("Cryptodome (Android: pure-Python AES; the bundled Windows build cannot run here)")
			return
		if name == "Cryptodome.Cipher":
			module.__path__ = []
			return
		if name == "Cryptodome.Cipher.AES":
			from nvidiator import _crypto

			if not _crypto.selfTest():
				raise ImportError("Cryptodome.AES failed its NIST self-test")
			module.new = _crypto.new
			module.MODE_GCM = _crypto.MODE_GCM
			module.MODE_ECB = _crypto.MODE_ECB
			module.MODE_CBC = _crypto.MODE_CBC
			return
		if name in ("Cryptodome.Util", "Cryptodome.Hash", "Cryptodome.Random"):
			module.__path__ = []
			if name == "Cryptodome.Random":
				module.get_random_bytes = os.urandom
			return
		if name == "Cryptodome.Util.Padding":
			def pad(data_to_pad, block_size, style="pkcs7"):
				padding_len = block_size - (len(data_to_pad) % block_size)
				return bytes(data_to_pad) + bytes([padding_len] * padding_len)
			def unpad(padded_data, block_size, style="pkcs7"):
				data = bytes(padded_data)
				if not data or len(data) % block_size != 0:
					raise ValueError("Padding is incorrect.")
				n = data[-1]
				if n < 1 or n > block_size or data[-n:] != bytes([n] * n):
					raise ValueError("PKCS#7 padding is incorrect.")
				return data[:-n]
			module.pad = pad
			module.unpad = unpad
			return
		if name in ("Cryptodome.Hash.SHA256", "Cryptodome.Hash.SHA1", "Cryptodome.Hash.SHA512", "Cryptodome.Hash.MD5"):
			import hashlib
			algo = name.rpartition(".")[2].lower()
			module.new = lambda data=b"": getattr(hashlib, algo)(data)
			return
		if name == "Cryptodome.Hash.HMAC":
			import hmac as _hmac, hashlib
			module.new = lambda key, msg=b"", digestmod=hashlib.md5: _hmac.new(key, msg, digestmod)
			return
		raise ImportError("Nvidiator's Cryptodome does not provide %s" % name)


class _PycawFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
	"""An add-on's bundled pycaw talks to the Windows audio mixer through COM
	structures that cannot exist on this kernel. The stand-in keeps the add-on
	loading and its settings working; the mixer call sees no sessions, which is
	the truth on a phone: there are no per-application audio sessions here."""

	def find_spec(self, fullname, path=None, target=None):
		if not fullname.startswith("globalPlugins."):
			return None
		tail = fullname.rpartition(".")[2]
		if tail != "pycaw":
			return None
		if not _callerAddon(2):
			return None
		return importlib.machinery.ModuleSpec(fullname, self, is_package=not fullname.endswith(".pycaw.pycaw"))

	def create_module(self, spec):
		return None  # real module object, so sys.modules works normally

	def exec_module(self, module):
		name = module.__name__
		if not name.endswith(".pycaw.pycaw"):
			module.__path__ = []
			return

		class AudioUtilities:
			@staticmethod
			def GetAllSessions():
				return []

			@staticmethod
			def GetSpeakerVolume():
				return 1.0

		class _Interface:
			pass

		_note(name + " (Android: no Windows audio mixer, sessions list is empty)")
		module.AudioUtilities = AudioUtilities
		module.IChannelAudioVolume = _Interface
		module.ISimpleAudioVolume = _Interface
		module.IAudioMeterInformation = _Interface
		module.IAudioEndpointVolume = _Interface


class _WinDLLHost:
	"""ctypes.windll / ctypes.oledll on a non-Windows kernel: attribute reads answer
	stand-ins, so an add-on's `windll.wlanapi` at least imports. Calls become no-ops."""

	def __init__(self, name):
		self._name = name

	def __getattr__(self, name):
		stub = Stub("ctypes.%s.%s" % (self._name, name))
		return stub


class _RealGuidStructure(ctypes.Structure):
	_fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
		("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _primeLenientRoots():
	"""Names some lenient roots must really have, because they are used in places a
	stand-in cannot go (ctypes.Structure._fields_, attribute descriptors)."""
	try:
		import ctypes as _ct
		if not hasattr(_ct, "windll") or isinstance(getattr(_ct, "windll", None), _WinDLLHost):
			_ct.windll = _WindLLs()
		if not hasattr(_ct, "oledll") or isinstance(getattr(_ct, "oledll", None), _WinDLLHost):
			_ct.oledll = _WindLLs()
	except Exception:
		pass
	comtypes = sys.modules.get("comtypes")
	if comtypes is not None and not hasattr(comtypes, "GUID"):
		comtypes.GUID = _RealGuidStructure
		comtypes.IUnknown = object


class _ScriptRef:
	"""A stand-in script entry: callable, __func__ is a real function (its __doc__ is
	edit-able, as the clock add-on does), .gestures is a real list."""

	def __init__(self, name):
		def _script(*args, **kwargs):
			pass
		_script.__name__ = name
		_script.__qualname__ = name
		_script.category = None
		self.__func__ = _script
		self.gestures = []
		self.category = None
		self.canPropagate = False
		self.bypassInputHelp = False
		self.allowInSleepMode = False
		self.speakOnDemand = False

	def __call__(self, *args, **kwargs):
		return self.__func__(*args, **kwargs)

	@property
	def __doc__(self):
		return self.__func__.__doc__

	@__doc__.setter
	def __doc__(self, value):
		self.__func__.__doc__ = value

	def __getattr__(self, name):
		# anything else scripts carry (category, qualname-ish probes) reads through
		if name == "__qualname__":
			return self.__func__.__qualname__
		if name == "__name__":
			return self.__func__.__name__
		raise AttributeError(name)


class _BlockAction:
	"""gui.blockAction, real enough to decorate with. On Android there is no secure
	mode to block for, so `when(context)` is a pass-through decorator."""

	class Context:
		SECURE_MODE = "secureMode"
		BROWSE_MODE = "browseMode"
		FOCUS_MODE = "focusMode"
		SETTINGS = "settings"
		MODAL_DIALOG_OPEN = "modalDialogOpen"
		EDIT_WITH_FOCUS = "editWithFocus"
		NO_MODAL_DIALOG_OPEN = "noModalDialogOpen"

	class _Pass:
		def __init__(self, ctx):
			self.ctx = ctx

		def __call__(self, func):
			return func

	def __init__(self):
		self._blocked = set()

	def when(self, context):
		return self._Pass(context)

	def block(self, context=None):
		self._blocked.add(context)

	def unblock(self, context=None):
		self._blocked.clear()


class _CommandsHost:
	"""globalCommands.commands. Every script_* name answers a real bound method, so
	`commands.script_x.__func__.__doc__` (the clock add-on does this) keeps working."""

	def __init__(self):
		self._owner = self

	def __getattr__(self, name):
		if name.startswith("script_"):
			# A real object: callable, with a real __func__ whose __doc__ add-ons edit,
			# and .gestures NVDA scripts answer (charInfo reuses them).
			ref = _ScriptRef(name)
			self.__dict__[name] = ref
			return ref
		stub = Stub("globalCommands.commands." + name)
		self.__dict__[name] = stub
		return stub


# --- parts with real behaviour -----------------------------------------------------------------


class CallLater:
	"""wx.CallLater / core.callLater: runs a function after a delay, on a Python timer thread."""

	def __init__(self, delay, callable_, *args, **kwargs):
		self._timer = threading.Timer(max(delay, 0) / 1000.0, self._run)
		self._timer.daemon = True
		self._callable, self._args, self._kwargs = callable_, args, kwargs
		self._done = False
		self._timer.start()

	def _run(self):
		self._done = True
		try:
			self._callable(*self._args, **self._kwargs)
		except Exception:
			try:
				from logHandler import log

				log.error("Error in a delayed call", exc_info=True)
			except Exception:
				pass

	def Stop(self):
		self._timer.cancel()

	stop = Stop

	def IsRunning(self):
		return not self._done and self._timer.is_alive()

	isRunning = IsRunning


def callAfter(callable_, *args, **kwargs):
	"""wx.CallAfter: run soon, off the caller's stack."""
	return CallLater(0, callable_, *args, **kwargs)


def _makeLenient(name: str, **attrs) -> LenientModule:
	mod = sys.modules.get(name)
	if not isinstance(mod, LenientModule):
		mod = LenientModule(name)
		mod.__path__ = []
		sys.modules[name] = mod
	for k, v in attrs.items():
		mod.__dict__[k] = v
	return mod


#: Names real NVDA code reads from textInfos without calling anything.
_TEXTINFO_CONSTANTS = dict(
	POSITION_FIRST="first", POSITION_LAST="last", POSITION_CARET="caret", POSITION_SELECTION="selection",
	POSITION_ALL="all", UNIT_CHARACTER="character", UNIT_WORD="word", UNIT_LINE="line",
	UNIT_SENTENCE="sentence", UNIT_PARAGRAPH="paragraph", UNIT_PAGE="page", UNIT_TABLE="table",
	UNIT_ROW="row", UNIT_COLUMN="column", UNIT_CELL="cell", UNIT_STORY="story", UNIT_READINGCHUNK="readingChunk",
)

#: Config sub-modules add-ons import. `config` is a plain module here, so they are pre-registered.
_CONFIG_SUBMODULES = ("configFlags", "configSpec", "profileUpgrader", "featureFlag", "registry", "aggregatedSection")


def install() -> None:
	"""Makes the stand-ins available. Safe to call again."""
	global _installed
	if _installed:
		return
	_installed = True

	# The locale data (characterDescriptions.dic, symbols.dic and friends) lives where the
	# app unpacked it; on the device Java points appDir there. In the test harness the same
	# files are in the project's assets, so point appDir at them when nothing else did:
	# add-ons that ask for symbol processors get the real English data.
	if "NVIDIATOR_APPDIR" not in os.environ:
		_assetsDir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
			os.path.abspath(__file__)))), "assets", "nvda")
		if os.path.isdir(os.path.join(_assetsDir, "locale", "en")):
			os.environ["NVIDIATOR_APPDIR"] = _assetsDir

	try:
		from nvidiator import netSetup

		netSetup.install()
	except Exception:
		pass
	if not any(isinstance(f, _Finder) for f in sys.meta_path):
		sys.meta_path.append(_Finder())
	if not any(isinstance(f, _PycawFinder) for f in sys.meta_path):
		sys.meta_path.insert(0, _PycawFinder())
	if not any(isinstance(f, _CryptodomeFinder) for f in sys.meta_path):
		sys.meta_path.insert(0, _CryptodomeFinder())

	gc = sys.modules.get("globalCommands")
	if gc is not None and "commands" not in gc.__dict__:
		gc.commands = _CommandsHost()

	# textInfos is a real module now (see textInfos.py); nothing to stand in for here.
	for sub in _CONFIG_SUBMODULES:
		sys.modules.setdefault("config." + sub, LenientModule("config." + sub))
		sys.modules["config." + sub].__path__ = []
	_primeLenientRoots()

	# platform.machine() on Windows answers the NVDA architecture vocabulary (AMD64 on
	# the common PC, ARM64 on the ARM laptops this port's add-ons also target). The
	# phone's kernel answers "aarch64"/"x86_64", which add-ons that branch on the
	# architecture (RDAccess) cannot read. The mapped answer is the truth: this app is
	# an arm64-v8a package (or x86_64 on an emulator).
	try:
		import platform as _platform

		if not getattr(_platform, "_nvidiatorMapped", False):
			_origMachine = _platform.machine

			def _machine():
				m = (_origMachine() or "").lower()
				if m in ("x86_64", "amd64"):
					return "AMD64"
				if m.startswith("aarch64") or m.startswith("arm64") or m.startswith("armv"):
					return "ARM64"
				return m

			_platform.machine = _machine
			_platform._nvidiatorMapped = True
	except Exception:
		pass

	# sysconfig.get_platform() answers the build platform (win-amd64 and friends on
	# Windows builds). Add-ons that pick DLL folders by it (RDAccess) need the Windows
	# vocabulary; the phone runs a Chromium/Android build, so it is mapped to the real
	# package ABI.
	try:
		import sysconfig as _sysconfig

		if not getattr(_sysconfig, "_nvidiatorMapped", False):

			def _getPlatform():
				# The answer is always spoken in NVDA's Windows vocabulary, because the
				# askers (RDAccess and friends) only recognise those words. On the phone
				# the package is arm64; on this desk the test harness runs x86_64.
				try:
					import jnius_config  # noqa: F401

					return "win-arm64"  # pragma: no cover - only true on device
				except Exception:
					pass
				import platform as _pl

				return "win-arm64" if _pl.machine() == "ARM64" else "win-amd64"

			_sysconfig.get_platform = _getPlatform
			_sysconfig._nvidiatorMapped = True
	except Exception:
		pass

	# os.startfile opens a folder or file in the system's file manager on Windows. On
	# Android the service hands the path to the Files app, so add-ons' "open themes
	# folder" buttons do what they say.
	try:
		import os as _os

		if not hasattr(_os, "startfile"):

			def _startfile(path):
				from nvidiator import androidApi

				return androidApi.openPath(str(path))

			_os.startfile = _startfile
	except Exception:
		pass

	# Real, small modules (versionInfo, buildVersion, queueHandler, core, wx) are normal files
	# in this folder. Imports of them fall through to those files; nothing to register here.

	# Old libraries some add-ons bundle use @enum.unique with values that alias when the C
	# extension they expect is absent. Python 3.13 turns that into a hard ValueError; a warning
	# keeps those libraries importable, as on older Pythons.
	try:
		import enum as _enum
		import warnings as _warnings

		_unique = _enum.unique

		def _lenientUnique(item, *args, **kwargs):
			with _warnings.catch_warnings():
				_warnings.simplefilter("always")
				try:
					return _unique(item, *args, **kwargs)
				except ValueError as e:
					_warnings.warn("enum.unique: %s" % e)
					return item

		_enum.unique = _lenientUnique
	except Exception:
		pass

	# NVDA installs gettext _ into builtins, so add-ons that never call initTranslation can
	# still write _("...") at module or class-body level. Fall back to identity translation.
	import builtins

	for _fn, _default in (("_", lambda s: s), ("ngettext", lambda s, p, n: s if n == 1 else p),
			("pgettext", lambda c, s: s), ("npgettext", lambda c, s, p, n: s if n == 1 else p)):
		if not hasattr(builtins, _fn):
			setattr(builtins, _fn, _default)
	if not hasattr(builtins, "WindowsError"):
		setattr(builtins, "WindowsError", OSError)

	# v3.0: Universal metaclass conflict resolver so add-ons mixing wx, ABC, Protocol,
	# Enum, ScriptableObject, or custom metaclasses (e.g. Advanced Audio Themes,
	# EnhancedFindDialog) never fail with "TypeError: metaclass conflict".
	try:
		import builtins as _bi
		if not getattr(_bi.__build_class__, "_nvidiatorMetaSafe", False):
			_orig_build_class = _bi.__build_class__
			_merged_metas = {}

			def _safe_build_class(func, name, *bases, **kwds):
				try:
					return _orig_build_class(func, name, *bases, **kwds)
				except TypeError as exc:
					msg = str(exc).lower()
					if "metaclass conflict" in msg:
						metas = []
						explicit = kwds.get("metaclass")
						if isinstance(explicit, type):
							metas.append(explicit)
						for b in bases:
							m = type(b)
							if m is not type and m not in metas:
								metas.append(m)
						leaves = [m for m in metas if not any(o is not m and issubclass(o, m) for o in metas)]
						if not leaves:
							raise
						key = tuple(leaves)
						combined = _merged_metas.get(key)
						if combined is None:
							try:
								combined = type("_CombinedMeta_" + "_".join(m.__name__ for m in leaves), key, {})
							except TypeError:
								# Layout conflict between C-level metaclasses: fall back to primary metaclass
								combined = leaves[0]
							_merged_metas[key] = combined
						new_kwds = dict(kwds)
						new_kwds["metaclass"] = combined
						try:
							return _orig_build_class(func, name, *bases, **new_kwds)
						except TypeError:
							# Drop conflicting secondary bases if C layout still conflicts
							return _orig_build_class(func, name, bases[0] if bases else object)
					if "lay-out conflict" in msg or "layout conflict" in msg:
						# Keep primary base and any non-conflicting bases (drops C-layout stubs like _Any(int))
						safe_bases = []
						for b in bases:
							if isinstance(b, type) and issubclass(b, int) and safe_bases:
								continue
							safe_bases.append(b)
						if len(safe_bases) == len(bases) and len(bases) > 1:
							safe_bases = [bases[0]]
						return _orig_build_class(func, name, *safe_bases, **kwds)
					raise

			_safe_build_class._nvidiatorMetaSafe = True
			_bi.__build_class__ = _safe_build_class
	except Exception:
		pass

	# Provide real sip module with wrappertype = SIPABCMeta
	try:
		if "sip" not in sys.modules:
			_sipMod = types.ModuleType("sip")
			_sipMod.wrappertype = _SIPABCMeta
			_sipMod.isdeleted = lambda obj: bool(getattr(obj, "_destroyed", False))
			sys.modules["sip"] = _sipMod
	except Exception:
		pass

	# Make locale.setlocale(LC_TIME, "") safe on Android where OS locale tables are absent
	try:
		import locale as _loc
		if not getattr(_loc.setlocale, "_nvidiatorSafe", False):
			_orig_setlocale = _loc.setlocale

			def _safe_setlocale(category, loc=None):
				try:
					return _orig_setlocale(category, loc)
				except _loc.Error:
					return "C"

			_safe_setlocale._nvidiatorSafe = True
			_loc.setlocale = _safe_setlocale
	except Exception:
		pass


	# psutil runs on Android but finds no battery there. When it answers None, fall back
	# to the phone's own battery service, so monitoring add-ons see real numbers. When
	# psutil is not installed at all, a small real one stands in: battery answers from the
	# phone, memory answers from the kernel.
	try:
		try:
			import psutil as _psutil
		except ImportError:
			_psutil = None

		if _psutil is None:
			_psutil = types.ModuleType("psutil")
			sys.modules["psutil"] = _psutil

		# 2.6: the small stand-in answers from the kernel's /proc files, so add-ons that list
		# processes or read CPU and memory use (Task Explorer, resource monitors) can load.
		if not hasattr(_psutil, "cpu_count"):
			import os as _os

			def _cpu_count(logical=True):
				return _os.cpu_count() or 1

			def _cpu_percent(interval=None, percpu=False):
				return [0.0] * _cpu_count() if percpu else 0.0

			def _virtual_memory():
				info = {}
				try:
					with open("/proc/meminfo") as f:
						for line in f:
							k, _, v = line.partition(":")
							info[k] = int(v.split()[0]) * 1024
				except Exception:
					pass
				total = info.get("MemTotal", 0)
				avail = info.get("MemAvailable", info.get("MemFree", 0))
				return types.SimpleNamespace(total=total, available=avail, used=total - avail, free=info.get("MemFree", 0),
					percent=(100.0 * (total - avail) / total) if total else 0.0)

			class _Process:
				def __init__(self, pid=None):
					self.pid = pid if pid is not None else _os.getpid()
					self.info = {"pid": self.pid, "name": "process"}

				def name(self):
					try:
						with open("/proc/%d/comm" % self.pid) as f:
							return f.read().strip()
					except Exception:
						return "process"

				def cpu_percent(self, interval=None):
					return 0.0

				def memory_info(self):
					rss = 0
					try:
						with open("/proc/%d/statm" % self.pid) as f:
							rss = int(f.read().split()[1]) * 4096
					except Exception:
						pass
					return types.SimpleNamespace(rss=rss, vms=rss)

				def is_running(self):
					return _os.path.exists("/proc/%d" % self.pid)

				def kill(self):
					pass

				terminate = kill

			def _process_iter(attrs=None, ad_value=None):
				try:
					for d in _os.listdir("/proc"):
						if d.isdigit():
							p = _Process(int(d))
							p.info = {"pid": p.pid, "name": p.name()}
							yield p
				except Exception:
					return

			_psutil.cpu_count = _cpu_count
			_psutil.cpu_percent = _cpu_percent
			_psutil.virtual_memory = _virtual_memory
			_psutil.Process = _Process
			_psutil.process_iter = _process_iter
			_psutil.pids = lambda: [int(d) for d in _os.listdir("/proc") if d.isdigit()]
			_psutil.NoSuchProcess = type("NoSuchProcess", (Exception,), {})
			_psutil.AccessDenied = type("AccessDenied", (Exception,), {})
			_psutil.__path__ = []

		_origSensorsBattery = getattr(_psutil, "sensors_battery", None)

		def _androidBatteryInfo():
			try:
				from nvidiator import androidApi

				return androidApi.battery() or {}
			except Exception:
				return {}

		def _batterySecondsLeft(info):
			counter = info.get("chargeCounterUah") or 0
			current = abs(info.get("currentNowUa") or 0)
			if not info.get("plugged") and counter > 0 and current > 0:
				try:
					return int(float(counter) / float(current) * 3600.0)
				except Exception:
					return _psutil.POWER_TIME_UNKNOWN if hasattr(_psutil, "POWER_TIME_UNKNOWN") else -1
			return _psutil.POWER_TIME_UNLIMITED if hasattr(_psutil, "POWER_TIME_UNLIMITED") else -2

		def _androidSensorsBattery():
			bat = _origSensorsBattery() if _origSensorsBattery is not None else None
			if bat is not None:
				return bat
			info = _androidBatteryInfo()
			if info:
				return types.SimpleNamespace(
					percent=float(info.get("percent", 0)),
					secsleft=_batterySecondsLeft(info),
					power_plugged=bool(info.get("plugged", False)),
				)
			return None

		if not hasattr(_psutil, "POWER_TIME_UNKNOWN"):
			_psutil.POWER_TIME_UNKNOWN = -1
			_psutil.POWER_TIME_UNLIMITED = -2
		if not hasattr(_psutil, "virtual_memory"):
			def _virtualMemory():
				try:
					with open("/proc/meminfo", encoding="utf-8") as f:
						fields = dict(line.split(":")[:2] for line in f if ":" in line)
					total = int(fields.get("MemTotal", "0").strip().split()[0]) * 1024
					available = int(fields.get("MemAvailable", fields.get("MemFree", "0")).strip().split()[0]) * 1024
					used = max(total - available, 0)
					percent = round(used * 100.0 / total, 1) if total else 0.0
					return types.SimpleNamespace(total=total, available=available, used=used, percent=percent)
				except Exception:
					return types.SimpleNamespace(total=0, available=0, used=0, percent=0.0)
			_psutil.virtual_memory = _virtualMemory
		if not hasattr(_psutil, "cpu_percent"):
			def _cpuPercent(interval=None):
				return 0.0  # Android exposes no per-process CPU to apps; honest zero.
			_psutil.cpu_percent = _cpuPercent
		_psutil.sensors_battery = _androidSensorsBattery
	except Exception:
		pass

	# Modules Nvidiator has in part: add-on code gets a stand-in for what is missing.
	for name in ("ui", "api", "config", "speech", "tones", "nvwave", "eventHandler", "inputCore",
			"scriptHandler", "languageHandler", "globalVars", "NVDAState", "logHandler", "characterProcessing",
			"globalPluginHandler", "appModuleHandler", "controlTypes", "addonHandler"):
		try:
			mod = importlib.import_module(name)
		except Exception:
			continue
		if type(mod) is types.ModuleType:
			try:
				mod.__class__ = _AddonLeniency
			except TypeError:
				pass

	class _OsForAddons(types.ModuleType):
		"""os on Android has no Windows-only functions. Add-on code gets no-ops for the ones
		add-ons call at import (add_dll_directory, startfile); other code still sees the truth,
		because libraries use these names to detect Windows."""

		def __getattr__(self, name):
			if name in ("add_dll_directory", "startfile") and _callerAddon(2):
				def _winOnly(*args, **kwargs):
					class _Handle:
						def close(self):
							pass

						def __enter__(self):
							return self

						def __exit__(self, *exc):
							self.close()
							return False

					return _Handle()

				_winOnly.__name__ = name
				return _winOnly
			raise AttributeError("module 'os' has no attribute %r" % name)

	try:
		import os as _os

		if type(_os) is types.ModuleType:
			_os.__class__ = _OsForAddons
	except Exception:
		pass

	try:
		import ctypes

		if type(ctypes) is types.ModuleType:
			ctypes.__class__ = _CtypesForAddons
		# `from ctypes import *` does not go through __getattr__, so the Windows-only names a
		# driver needs at import time (WINFUNCTYPE prototypes, WindowsError) must be real
		# attributes. Libraries do not use these to detect Windows, so this stays safe.
		if not hasattr(ctypes, "WINFUNCTYPE"):
			# A Windows function prototype is, at call-table level, the same machine as a
			# C function prototype: the add-on gets a real ctypes callback object, so
			# ctypes.cast(fn, c_void_p) and friends behave as on Windows.
			from nvidiator import bassAndroid as _bassAndroid
			ctypes.WINFUNCTYPE = _bassAndroid.winFuncType
			ctypes.PYFUNCTYPE = ctypes.PYFUNCTYPE

		# ctypes.cast on a non-ctypes argument would otherwise walk a conversion path
		# that eats gigabytes before failing; a stand-in pointer is the honest answer.
		_ctypesCast = ctypes.cast

		def _safeCast(obj, typ, *args, **kwargs):
			try:
				return _ctypesCast(obj, typ, *args, **kwargs)
			except (MemoryError, ctypes.ArgumentError, TypeError):
				try:
					return typ()
				except Exception:
					raise

		ctypes.cast = _safeCast

		# A Windows DLL loader whose loads and calls do nothing: `lib = WinDLL("x.dll")` gives a
		# stand-in instead of a NameError, so the driver still loads (its real call fails later,
		# which setSynth handles). Libraries do not detect Windows through these names.
		if not hasattr(ctypes, "WinDLL"):
			class _WinDLLStub:
				def __init__(self, name, mode=0, handle=None, use_errno=False, use_last_error=False, winmode=None):
					object.__setattr__(self, "_name", name)

				def __getattr__(self, name):
					if name.startswith("__") and name.endswith("__"):
						raise AttributeError(name)
					return Stub("ctypes.WinDLL(%r).%s" % (object.__getattribute__(self, "_name"), name))

				def __setattr__(self, name, value):
					pass

			_PlainStub = _WinDLLStub

			def _WinDLLOrBass(name, *args, **kwargs):
				low = str(name).replace("\\", "/").split("/")[-1].lower()
				if low.endswith("bass.dll") or low == "bass":
					from nvidiator import bassAndroid
					return bassAndroid.FakeBass(name)
				if "libaudiomgr" in low:
					from nvidiator.libAudioMgrAndroid import LibAudioMgrAndroid
					return LibAudioMgrAndroid()
				if "steam_audio" in low or low in ("phonon.dll", "libphonon.so"):
					from nvidiator import steamAudioAndroid
					return steamAudioAndroid.FakeSteamAudio(name)
				base = low.replace(".dll", "")
				if base in ("kernel32", "kernelbase", "user32", "winmm", "shell32", "powrprof"):
					return _WinLib(base)
				return _PlainStub(name, *args, **kwargs)

			ctypes.WinDLL = _WinDLLOrBass

		# v5.0: Intercept powercfg.exe /batteryreport so NVDABatteryReport generates real Android battery reports!
		try:
			import subprocess as _sp
			import os as _os
			if not getattr(_sp.Popen, "_nvdaPowercfgPatched", False):
				_orig_popen = _sp.Popen
				_orig_isfile = _os.path.isfile
				_orig_exists = _os.path.exists

				def _is_powercfg(p):
					return str(p or "").replace("\\", "/").lower().endswith("powercfg.exe")

				def _nvda_isfile(p):
					if _is_powercfg(p):
						return True
					return _orig_isfile(p)

				def _nvda_exists(p):
					if _is_powercfg(p):
						return True
					return _orig_exists(p)

				class _FakePowercfgProc:
					def __init__(self, out_path):
						self.returncode = 0
						self._out = out_path
						from nvidiator import batteryReportAndroid
						batteryReportAndroid.generateHtml(out_path)

					def communicate(self, input=None, timeout=None):
						return (f"Battery life report saved to file path {self._out}.", "")

					def wait(self, timeout=None):
						return 0

					def poll(self):
						return 0

				def _nvda_popen(args, *a, **kw):
					cmd_list = args if isinstance(args, (list, tuple)) else [str(args)]
					joined = " ".join(str(x) for x in cmd_list).lower()
					if "powercfg" in joined and "/batteryreport" in joined:
						out_path = None
						for idx_c, tok in enumerate(cmd_list):
							if str(tok).lower() == "/output" and idx_c + 1 < len(cmd_list):
								out_path = str(cmd_list[idx_c + 1])
								break
						if out_path:
							return _FakePowercfgProc(out_path)
					return _orig_popen(args, *a, **kw)

				_nvda_popen._nvdaPowercfgPatched = True
				_sp.Popen = _nvda_popen
				_os.path.isfile = _nvda_isfile
				_os.path.exists = _nvda_exists
		except Exception:
			pass

			ctypes.OleDLL = _WinDLLOrBass
			ctypes.WinDLL(
				"placeholder"
			)  # smoke the class once
			# windll/oledll are real loaders: user32's clipboard functions actually clear
			# and read the Android clipboard (see _WinLib); other libraries answer
			# honestly that the call did nothing.
			ctypes.windll = _WindLLs()
			ctypes.oledll = _WindLLs()
			ctypes.WinError = _ctypesWinError
			ctypes.wintypes if False else None
		# columnsReview and others do `from _ctypes import COMError` (a Windows-only name)
		try:
			import _ctypes as _ct

			if not hasattr(_ct, "COMError"):
				class COMError(Exception):
					"""Stand-in: no COM on Android."""

				_ct.COMError = COMError
			if not hasattr(ctypes, "COMError"):
				ctypes.COMError = _ct.COMError
		except Exception:
			pass
		# a Windows .pyd that Python already has (for example _sqlite3): use the phone's own module
		try:
			import importlib.util as _iu

			if not getattr(_iu.spec_from_file_location, "_nvidiatorPyd", False):
				_realSpec = _iu.spec_from_file_location

				def _spec(name, location=None, *a, **k):
					if location is not None and str(location).lower().endswith(".pyd"):
						try:
							base = str(name).split(".")[-1]
							found = _iu.find_spec(base)
							if found is not None:
								return found
						except Exception:
							pass
					return _realSpec(name, location, *a, **k)

				_spec._nvidiatorPyd = True
				_iu.spec_from_file_location = _spec
		except Exception:
			pass
		# steam_audio.dll (the Advanced Audio Themes add-on's 3D sound library) is Windows-only; a
		# real Python stand-in does its job (see steamAudioAndroid.py). Every other library loads as before.
		if not getattr(ctypes.CDLL, "_nvidiatorSteam", False):
			_RealCDLL = ctypes.CDLL

			class _CDLLWithSteam(_RealCDLL):
				_nvidiatorSteam = True

				def __new__(cls, name=None, *args, **kwargs):
					try:
						if name:
							low = str(name).replace("\\", "/").split("/")[-1].lower()
							if "steam_audio" in low or low in ("phonon.dll", "libphonon.so"):
								from nvidiator import steamAudioAndroid
								return steamAudioAndroid.FakeSteamAudio(name)
							if low.endswith("bass.dll") or low == "bass":
								from nvidiator import bassAndroid
								return bassAndroid.FakeBass(name)
					except Exception:
						pass
					return _RealCDLL.__new__(cls)

			ctypes.CDLL = _CDLLWithSteam
		if not hasattr(ctypes, "WindowsError"):
			ctypes.WindowsError = OSError
		try:
			import ctypes.wintypes  # noqa: F401
		except Exception:
			from nvidiator import wintypesAndroid as _wt
			sys.modules["ctypes.wintypes"] = _wt
			ctypes.wintypes = _wt
	except Exception:
		pass


def _installV7CompatLayers():
	"""v7.0 additional Windows compatibility layers: winsound, pyperclip, keyboard, pynput, and SAPI.SpVoice -> NVDA speech."""
	import sys, types

	# 1. winsound -> real Android tones/audio. Nvidiator's own winsound module (Beep,
	# PlaySound, MessageBeep and every SND_/MB_ constant) is preferred; the stub below is only
	# a fallback, and either way every constant Windows has is present (Weather Plus needs
	# MB_ICONEXCLAMATION).
	if "winsound" not in sys.modules:
		try:
			import winsound as _realWs  # noqa: F401
		except Exception:
			pass
	if "winsound" not in sys.modules:
		ws = types.ModuleType("winsound")
		ws.SND_FILENAME = 0x20000
		ws.SND_ASYNC = 0x1
		ws.SND_SYNC = 0x0
		ws.SND_NODEFAULT = 0x2
		ws.SND_MEMORY = 0x4
		ws.SND_PURGE = 0x40
		ws.MB_OK = 0x0
		ws.MB_ICONHAND = 0x10
		ws.MB_ICONASTERISK = 0x40
		def _beep(freq, dur):
			try:
				import tones
				tones.beep(int(freq), int(dur))
			except Exception:
				pass
		def _play_sound(sound, flags=0):
			try:
				if isinstance(sound, str) and sound:
					import nvwave
					nvwave.playWaveFile(sound, asynchronous=bool(flags & 0x1))
			except Exception:
				pass
		def _msg_beep(tp=0):
			_beep(440 if tp == 0 else 880, 120)
		ws.Beep = _beep
		ws.PlaySound = _play_sound
		ws.MessageBeep = _msg_beep
		sys.modules["winsound"] = ws
	_ws = sys.modules.get("winsound")
	for _k, _v in (("SND_FILENAME", 0x20000), ("SND_ALIAS", 0x10000), ("SND_ASYNC", 0x1), ("SND_SYNC", 0x0),
			("SND_NODEFAULT", 0x2), ("SND_MEMORY", 0x4), ("SND_LOOP", 0x8), ("SND_NOSTOP", 0x10),
			("SND_NOWAIT", 0x2000), ("SND_PURGE", 0x40), ("SND_APPLICATION", 0x80), ("MB_OK", 0x0),
			("MB_ICONHAND", 0x10), ("MB_ICONQUESTION", 0x20), ("MB_ICONEXCLAMATION", 0x30),
			("MB_ICONASTERISK", 0x40)):
		if _ws is not None and not hasattr(_ws, _k):
			setattr(_ws, _k, _v)

	# 2. pyperclip -> real NVDA Android clipboard
	if "pyperclip" not in sys.modules:
		pc = types.ModuleType("pyperclip")
		def _copy(text):
			try:
				import api
				api.copyToClip(str(text))
			except Exception:
				pass
		def _paste():
			try:
				import api
				return api.getClipData() or ""
			except Exception:
				return ""
		pc.copy = _copy
		pc.paste = _paste
		sys.modules["pyperclip"] = pc

	# 3. keyboard & pynput -> NVDA gesture/key compatibility
	if "keyboard" not in sys.modules:
		kb = types.ModuleType("keyboard")
		kb.is_pressed = lambda key: False
		kb.send = lambda hotkey, do_press=True, do_release=True: None
		kb.write = lambda text, delay=0: None
		kb.add_hotkey = lambda hotkey, callback, args=(), suppress=False, timeout=1, trigger_on_release=False: None
		kb.remove_hotkey = lambda hotkey: None
		sys.modules["keyboard"] = kb

	if "pynput" not in sys.modules:
		pn = types.ModuleType("pynput")
		pn_kb = types.ModuleType("pynput.keyboard")
		class _Key:
			enter = "enter"; space = "space"; esc = "escape"; tab = "tab"; backspace = "backspace"
			up = "up"; down = "down"; left = "left"; right = "right"
		class _Controller:
			def press(self, k): pass
			def release(self, k): pass
			def tap(self, k): pass
			def type(self, s): pass
		class _Listener:
			def __init__(self, on_press=None, on_release=None, **kw): pass
			def start(self): pass
			def stop(self): pass
			def join(self): pass
		pn_kb.Key = _Key
		pn_kb.Controller = _Controller
		pn_kb.Listener = _Listener
		pn.keyboard = pn_kb
		sys.modules["pynput"] = pn
		sys.modules["pynput.keyboard"] = pn_kb

	# 4. SAPI.SpVoice COM -> real NVDA / Android TTS routing
	class _SapiSpVoice:
		def __init__(self):
			self.Rate = 0
			self.Volume = 100
		def Speak(self, text, flags=0):
			try:
				import speech
				if text:
					speech.speakText(str(text))
			except Exception:
				try:
					from nvidiator import androidApi
					if text:
						androidApi.speak(str(text), bool(flags & 2))
				except Exception:
					pass
			return 0
		def GetVoices(self, *args):
			return []
		def Pause(self): pass
		def Resume(self): pass
		def Skip(self, *args): return 0

	w32 = sys.modules.get("win32com.client")
	if w32 is not None and not getattr(w32, "_v7_sapi_patched", False):
		_orig_dispatch = getattr(w32, "Dispatch", None)
		def _dispatch(prog_id, *a, **kw):
			if isinstance(prog_id, str) and "sapi.spvoice" in prog_id.lower():
				return _SapiSpVoice()
			return _orig_dispatch(prog_id, *a, **kw) if callable(_orig_dispatch) else _SapiSpVoice()
		w32.Dispatch = _dispatch
		w32._v7_sapi_patched = True

try:
	_installV7CompatLayers()
except Exception:
	pass
