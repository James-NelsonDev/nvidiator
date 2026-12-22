# Nvidiator Android: the Android stand-ins for NVDA's api, speech, tones, ui and nvwave modules,
# for use from the Python console. They call back into the running AccessibilityService.
# Part of Nvidiator Android, an unofficial port of NVDA to Android.
# Not affiliated with NV Access. Covered by the GNU General Public License, version 2.
#
# focus, nav, fg and caretObj are real android.view.accessibility.AccessibilityNodeInfo objects,
# so in the console you can call any Java method on them through Chaquopy, for example
# nav.getText(), nav.getClassName(), nav.getChildCount() or nav.performAction(16) (click).

import types

from nvidiator import trace

#: The NvidiatorService Java object, set by the service when it starts.
_service = None


def setService(service):
	global _service
	_service = service
	# The service must reach the canonical sys.modules instance too: when an add-on's
	# lib dir shadows this module, a later import can answer a second instance, and
	# speech must still find the reader.
	try:
		import sys as _sys

		canon = _sys.modules.get(__name__)
		if canon is not None and canon is not _sys.modules.get("nvidiator.androidApi", canon):
			canon._service = service
		else:
			canon = _sys.modules.get("nvidiator.androidApi")
			if canon is not None:
				canon._service = service
	except Exception:
		pass


def _svc():
	if _service is None:
		raise RuntimeError("The Nvidiator screen reader is not running")
	return _service


# --- api ---------------------------------------------------------------------------------


def _wrapNode(node):
	"""Gives add-ons an NVDA object (treeInterceptor, role, name...) around the real Android
	node, instead of the raw Java object NVDA add-ons would choke on. The node's own Java
	methods still work through the wrapper. With no node (nothing focused yet) a real object
	still comes back, because NVDA's api never returns None and add-ons read obj.appModule."""
	if node is None:
		try:
			from NVDAObjects import NVDAObject

			return NVDAObject(name="", appName="android")
		except Exception:
			return None
	try:
		from NVDAObjects import AndroidNVDAObject as NVDAObject
		from nvidiator import androidRoles

		props = androidRoles.propertiesForNode(_nodeToProps(node))
		return NVDAObject(
			role=props.get("role"),
			states=props.get("states"),
			name=props.get("name", ""),
			value=props.get("value"),
			description=props.get("description", ""),
			windowClassName=props.get("cls", ""),
			appName=props.get("pkg", ""),
			roleText=props.get("roleText"),
			node=node,
		)
	except Exception:
		return node


def _nodeToProps(node):
	"""Reads one Android node's properties through its own Java methods, as Nodes.toJson
	does on the Java side, so role and state mapping stays in one place."""
	d = {}

	def g(name, default=False):
		try:
			v = getattr(node, name)
			return v() if callable(v) else v
		except Exception:
			return default

	try:
		d["cls"] = str(g("getClassName") or "")
	except Exception:
		d["cls"] = ""
	try:
		d["text"] = str(g("getText") or "")
	except Exception:
		d["text"] = ""
	try:
		d["desc"] = str(g("getContentDescription") or "")
	except Exception:
		d["desc"] = ""
	d["checkable"] = bool(g("isCheckable"))
	d["checked"] = 1 if bool(g("isChecked")) else 0
	d["focusable"] = bool(g("isFocusable"))
	d["focused"] = bool(g("isFocused"))
	d["selected"] = bool(g("isSelected"))
	d["clickable"] = bool(g("isClickable"))
	d["enabled"] = bool(g("isEnabled"))
	d["password"] = bool(g("isPassword"))
	d["multiLine"] = bool(g("isMultiLine")) and bool(g("isEditable"))
	d["editable"] = bool(g("isEditable"))
	d["scrollable"] = bool(g("isScrollable"))
	try:
		cii = node.getCollectionItemInfo()
		if cii is not None and bool(cii.isHeading()):
			d["heading"] = True
			try:
				lv = cii.getHeadingLevel()
				if lv and lv >= 1:
					d["headingLevel"] = lv
			except Exception:
				pass
	except Exception:
		pass
	try:
		ri = node.getRangeInfo()
		if ri is not None:
			d["range"] = {"value": float(ri.getValue()), "min": float(ri.getMin()), "max": float(ri.getMax())}
			d["rangeAdjustable"] = "SeekBar" in d["cls"]
	except Exception:
		pass
	if bool(g("isExpanded")):
		d["expand"] = "expanded"
	elif bool(g("isCollapsed")):
		d["expand"] = "collapsed"
	try:
		d["pkg"] = str(node.getPackageName() or "")
	except Exception:
		d["pkg"] = ""
	d["name"] = d["text"] or d["desc"]
	d["description"] = d["desc"] if d["desc"] and d["desc"] != d["text"] else ""
	return d


def getFocusObject():
	"""The focused object as an NVDA object, like NVDA's api.getFocusObject()."""
	if not _service:
		return None
	return _wrapNode(_svc().pyGetFocus())


def getNavigatorObject():
	"""The navigator object as an NVDA object, like api.getNavigatorObject()."""
	if not _service:
		return None
	return _wrapNode(_svc().pyGetNavigator())


def getForegroundObject():
	"""The foreground object as an NVDA object, like api.getForegroundObject()."""
	if not _service:
		return None
	return _wrapNode(_svc().pyGetForeground())


def focusBounds():
	"""The focused node's screen bounds as {"left","top","width","height"}, or {}."""
	try:
		node = getFocusObject()
		loc = getattr(node, "location", None) if node is not None else None
		if loc:
			return {"left": int(loc[0]), "top": int(loc[1]), "width": int(loc[2]), "height": int(loc[3])}
	except Exception:
		pass
	return {}


def foregroundPackage():
	"""The foreground app's package name (what Android calls the window)."""
	try:
		node = getForegroundObject()
		if node is not None:
			return str(getattr(node, "appModule", "") or "")
	except Exception:
		pass
	return ""


def getCaretObject():
	"""The focused editable node, or the focus object."""
	return getFocusObject()


def getFocusAncestors():
	"""The ancestors of the focus, root first, like api.getFocusAncestors()."""
	obj = getFocusObject()
	out = []
	while obj is not None:
		obj = obj.getParent()
		if obj is not None:
			out.insert(0, obj)
	return out


def snapshot(name):
	"""The object as it was when the NVDA menu or the console was opened (NVDA's snapshot)."""
	return _svc().pySnapshot(name) if _service else None


def setNavigatorObject(obj):
	"""Move the navigator (accessibility focus) to a node and speak it."""
	return bool(_svc().pyNavigateTo(obj))


def describe(obj=None) -> str:
	"""What the screen reader would say for a node (the navigator object by default)."""
	if obj is None:
		obj = getNavigatorObject()
	return str(_svc().pyDescribe(obj)) if obj is not None else ""


def getClipData() -> str:
	return str(_svc().pyGetClip() or "")


def copyToClip(text: str, *args, **kwargs) -> bool:
	return bool(_svc().pyCopyToClip(str(text)))


#: NVDA's own name for reading the clipboard (api.getClip).
getClip = getClipData


# --- gaming mode --------------------------------------------------------------------------

def toggleGame() -> None:
	"""Adds or removes the app on screen from gaming mode (the Tools menu item)."""
	_svc().pyToggleGame()


# --- speech ------------------------------------------------------------------------------


def _speak(text, interrupt=False):
	trace.mark("SPK-PY", "pySpeak", interrupt=interrupt, text=trace.text(text))
	_svc().pySpeak(str(text), bool(interrupt))


speech = types.SimpleNamespace(
	speakMessage=lambda text: _speak(text),
	speakText=lambda text: _speak(text),
	speak=lambda seq: _speak(" ".join(str(s) for s in seq if isinstance(s, str))),
	speakSpelling=lambda text: _svc().pySpell(str(text)),
	cancelSpeech=lambda: _svc().pyCancelSpeech(),
	getState=lambda: str(_svc().pySpeechMode()),
)


# --- ui ----------------------------------------------------------------------------------

ui = types.SimpleNamespace(
	message=lambda text, *a, **k: _speak(text),
	reviewMessage=lambda text, *a, **k: _speak(text),
)


# --- tones and nvwave --------------------------------------------------------------------

#: How many sounds this session really sent to the phone. The synthesizer probe watches this:
#: a chosen synthesizer that cannot make the phone produce any sound is not used.
_audioOut = 0


def _noteAudioOut():
	global _audioOut
	_audioOut += 1


def audioOutputCount():
	return _audioOut


def _beep(hz: float, length: int, left: int = 50, right: int = 50, **kwargs):
	_svc().pyBeep(float(hz), int(length), int(left), int(right))
	_noteAudioOut()


tones = types.SimpleNamespace(beep=_beep)


def _playWaveFile(fileName: str, asynchronous: bool = True, **kwargs):
	"""Plays one of NVDA's sounds by name, e.g. nvwave.playWaveFile('waves\\\\start.wav')."""
	name = str(fileName).replace("\\", "/").split("/")[-1]
	if name.endswith(".wav"):
		name = name[:-4]
	_svc().pyPlaySound(name)
	_noteAudioOut()


nvwave = types.SimpleNamespace(playWaveFile=_playWaveFile)


def playFile(path: str) -> None:
	"""Plays a .wav file from a path, e.g. a sound shipped inside an add-on."""
	_svc().pyPlayFile(str(path))
	_noteAudioOut()


def playFileStereo(path: str, left: int = 50, right: int = 50) -> None:
	"""Plays a .wav with stereo volumes, so add-ons' spatial sounds keep their side."""
	try:
		_svc().pyPlayFileStereo(str(path), int(left), int(right))
	except Exception:
		_svc().pyPlayFile(str(path))
	_noteAudioOut()


def getPref(key: str) -> str:
	"""The reader's own setting (Advanced/Mouse), shared with the Android settings screen."""
	try:
		return str(_svc().pyGetPref(str(key)) or "")
	except Exception:
		return ""


def setPref(key: str, value) -> bool:
	try:
		return bool(_svc().pySetPref(str(key), str(value)))
	except Exception:
		return False


def espeakDirs() -> str:
	"""JSON {dataDir, libDir} for the bundled eSpeak NG, extracted once on first use."""
	try:
		return str(_svc().pyEspeakDirs() or "")
	except Exception:
		return ""


def louisDirs() -> str:
	"""JSON {tablesDir, libDir} for the bundled liblouis, or "" when the phone has none."""
	try:
		return str(_svc().pyLouisDirs() or "")
	except Exception:
		return ""


def pcmOpen(channels: int, samplesPerSec: int) -> int:
	"""Opens one 16-bit PCM player on the phone (its own AudioTrack). -1 means it could not."""
	try:
		return int(_svc().pyPcmOpen(int(channels), int(samplesPerSec)))
	except Exception:
		return -1


def pcmWrite(handle: int, data: bytes) -> None:
	_svc().pyPcmWrite(int(handle), bytes(data))
	_noteAudioOut()


def pcmStopH(handle: int) -> None:
	try:
		_svc().pyPcmStopH(int(handle))
	except Exception:
		pass


def pcmPauseH(handle: int, pause: bool) -> None:
	try:
		_svc().pyPcmPauseH(int(handle), bool(pause))
	except Exception:
		pass


def pcmVolume(handle: int, left: float, right: float) -> None:
	try:
		_svc().pyPcmVolume(int(handle), float(left), float(right))
	except Exception:
		pass


def pcmPitch(handle: int, ratio: float) -> None:
	try:
		_svc().pyPcmPitch(int(handle), float(ratio))
	except Exception:
		pass


def pcmCloseH(handle: int) -> None:
	try:
		_svc().pyPcmCloseH(int(handle))
	except Exception:
		pass


def pcmStop() -> None:
	try:
		_svc().pyPcmStop()
	except Exception:
		pass


def openUrl(url: str) -> None:
	"""Hands a URL to Android, which opens it in the browser (add-on donate/store buttons)."""
	_svc().pyOpenUrl(str(url))


def openPath(path: str) -> None:
	"""Opens a folder or file in the Files app (os.startfile on Windows)."""
	_svc().pyOpenPath(str(path))


def pickFile(token: str, title: str = "") -> None:
	"""Opens Android's file picker; the chosen file's path comes back to the bridge with
	this token (the wx.FileDialog waits on it)."""
	_svc().pyPickFile(str(token), str(title or ""))


def pickDir(token: str, title: str = "") -> None:
	"""Opens Android's directory picker; the picked folder's content URI comes back to
	the bridge with this token (the wx.DirDialog waits on it)."""
	try:
		svc = _svc()
		if hasattr(svc, "pyPickDirForForm"):
			svc.pyPickDirForForm(str(token))
		else:
			svc.pyPickFileForForm(str(token))
	except Exception:
		pass


def battery() -> dict:
	"""The phone's battery: {"percent": 0-100, "plugged": True/False}."""
	try:
		import json

		return json.loads(_svc().pyBattery() or "{}")
	except Exception:
		return {}


def takeScreenshot() -> str:
	"""A PNG of the screen, as a path; "" when this Android version cannot."""
	return str(_svc().pyTakeScreenshot() or "")


def screenSize() -> tuple:
	"""The screen size in pixels, as (width, height)."""
	try:
		return tuple(_svc().pyScreenSize())
	except Exception:
		return (1080, 2400)


def screenText() -> str:
	"""Everything visible on the screen as text (OCR add-ons read this)."""
	try:
		return str(_svc().pyScreenText() or "")
	except Exception:
		return ""


def getDesktopLocation() -> tuple:
	"""The desktop location as NVDA's desktop object has it: (top, left, width, height)."""
	try:
		w, h = screenSize()
		return (0, 0, int(w), int(h))
	except Exception:
		return (0, 0, 1080, 2400)


class _DesktopObject:
	"""The desktop object add-ons get from api.getDesktopObject. Its location is the
	whole screen, the way NVDA's desktop is."""

	name = "desktop"
	appName = "explorer"
	windowClassName = "Progman"
	role = None
	text = ""

	def __init__(self):
		self.location = getDesktopLocation()


def getDesktopObject():
	return _DesktopObject()


# --- add-on dialogs ----------------------------------------------------------------------------

def showForm(payload: str) -> None:
	"""Draws an add-on dialog (wx) as a form on screen. payload is wx's widget tree as JSON."""
	if _service is not None:
		_service.pyShowForm(str(payload))


def updateForm(payload: str) -> None:
	"""Refreshes a form that is already on screen after its widgets changed."""
	if _service is not None:
		_service.pyUpdateForm(str(payload))


def closeForm(token: str) -> None:
	"""Closes the form with this token, if it is open."""
	if _service is not None:
		_service.pyCloseForm(str(token))


def heartbeat() -> None:
	"""Long jobs (add-on loading, installs) call this now and then: still working, not frozen."""
	try:
		from com.irondonkey.nvidiator import NvdaPy

		NvdaPy.beat()
	except Exception:
		pass


def showMarkdownHelp(title: str, content: str, isHtml: bool = False) -> bool:
	"""Opens Markdown or HTML documentation in Android's accessible MarkdownHelpActivity."""
	if _service is None:
		return False
	try:
		_service.pyShowMarkdownHelp(str(title or "Help"), str(content or ""), bool(isHtml))
		return True
	except Exception:
		return False


def micAvailable() -> bool:
	"""True when Android RECORD_AUDIO permission is granted and the service is running."""
	if _service is None:
		return False
	try:
		return bool(_service.pyMicAvailable())
	except Exception:
		return False


def micOpen(sampleRate: int = 16000, channels: int = 1) -> int:
	"""Opens an Android AudioRecord microphone stream. Returns handle >= 0 or -1."""
	if _service is None:
		return -1
	try:
		return int(_service.pyMicOpen(int(sampleRate), int(channels)))
	except Exception:
		return -1


def micRead(handle: int, numBytes: int) -> bytes:
	"""Reads raw 16-bit PCM bytes from an open Android AudioRecord stream."""
	if _service is None or int(handle) < 0:
		return b""
	try:
		data = _service.pyMicRead(int(handle), int(numBytes))
		return bytes(data) if data else b""
	except Exception:
		return b""


def micClose(handle: int) -> None:
	"""Stops and releases an open Android AudioRecord stream."""
	if _service is None or int(handle) < 0:
		return
	try:
		_service.pyMicClose(int(handle))
	except Exception:
		pass
