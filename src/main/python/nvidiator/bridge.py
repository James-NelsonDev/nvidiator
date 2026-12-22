# Nvidiator Android: the functions the Java AccessibilityService calls through Chaquopy.
# Part of Nvidiator Android, an unofficial port of NVDA to Android.
# Not affiliated with NV Access. Covered by the GNU General Public License, version 2.
#
# Java sends plain JSON strings and gets plain strings back, so the bridge stays simple and
# can be tested on a desktop Python with the same inputs.

import json
import os
import sys

from nvidiator import trace

_ready = False


def init(appDir: str, lang: str) -> str:
	"""Point NVDA's modules at the extracted locale data and load the translation. Returns the
	NVDA locale actually used, e.g. 'ur' for an Android language of 'ur_PK'."""
	global _ready
	os.environ["NVIDIATOR_APPDIR"] = appDir
	import globalVars

	globalVars.appDir = appDir
	import languageHandler

	used = languageHandler.setLanguage(lang)
	# Import NVDA's modules only after _ is installed, as they translate at import time.
	import characterProcessing
	import controlTypes  # noqa: F401

	try:
		characterProcessing.initialize()
	except Exception:
		import traceback
		sys.stderr.write("characterProcessing.initialize failed, going on:\n" + traceback.format_exc())
	_ready = True
	return used


def setLanguage(lang: str) -> str:
	"""Switch NVDA's language. NVDA builds its role and state labels when controlTypes is
	imported (NVDA itself needs a restart to change language), so those modules are reloaded."""
	import languageHandler

	used = languageHandler.setLanguage(lang)
	for name in list(sys.modules):
		if (
			name == "characterProcessing"
			or name == "controlTypes"
			or name.startswith("controlTypes.")
			or name == "utils.displayString"
			or name in ("nvidiator.androidRoles", "nvidiator.speechPort")
		):
			del sys.modules[name]
	import nvidiator

	for sub in ("androidRoles", "speechPort"):
		if hasattr(nvidiator, sub):
			delattr(nvidiator, sub)
	import characterProcessing
	import controlTypes  # noqa: F401

	characterProcessing.initialize()
	return used


def setConfig(section: str, key: str, value) -> None:
	import config

	config.conf.push(section, key, value)


def saveConfig() -> bool:
	"""Writes add-on settings that have not reached the disk yet. The service calls this
	when the screen turns off, on unbind and on destroy."""
	try:
		import config

		return bool(config.flush())
	except Exception:
		return False


def pythonVersion() -> str:
	return sys.version.split()[0]


# --- Object speech -----------------------------------------------------------------------


def _reason(name: str):
	from controlTypes import OutputReason

	return {
		"focus": OutputReason.FOCUS,
		"query": OutputReason.QUERY,
		"change": OutputReason.CHANGE,
		"quicknav": OutputReason.QUICKNAV,
		"sayall": OutputReason.SAYALL,
	}.get(name, OutputReason.FOCUS)


def describe(nodeJson: str, reason: str = "focus") -> str:
	"""Speak one node the way NVDA speaks an object: name, role, value, states, description,
	placeholder, position."""
	from nvidiator import androidRoles, speechPort

	trace.mark("BRG-IN", "describe", reason=reason, nodeBytes=len(nodeJson or ""))
	n = json.loads(nodeJson)
	props = androidRoles.propertiesForNode(n)
	parts = speechPort.getPropertiesSpeech(_reason(reason), **props)
	out = " ".join(p for p in parts if p)
	trace.mark("BRG-OUT", "describe", role=getattr(props.get("role"), "name", "-"),
		name=trace.text(props.get("name")), text=trace.text(out))
	return out


def describeFocus(nodeJson: str, enteredJson: str, exitedJson: str, reason: str = "focus") -> str:
	"""Full NVDA-style announcement for a move: 'out of list', then the containers just entered
	('tool bar', 'list with 5 items'), then the object itself."""
	from nvidiator import androidRoles, speechPort

	out = []
	exited = json.loads(exitedJson) if exitedJson else []
	if exited:
		out += speechPort.getControlFieldExitSpeech([androidRoles.containerRoleText(c) for c in exited])
	for c in json.loads(enteredJson) if enteredJson else []:
		name = c.get("name") or ""
		parts = [name] if name else []
		count = (c.get("collection") or {}).get("items", 0)
		parts += speechPort.getControlFieldEnterSpeech(androidRoles.containerRoleText(c), count)
		out.append(" ".join(parts))
	out.append(describe(nodeJson, reason))
	joined = ", ".join(p for p in out if p)
	trace.mark("BRG-OUT", "describeFocus", entered=len(enteredJson or ""), exited=len(exitedJson or ""),
		text=trace.text(joined))
	return joined


def roleInfo(nodeJson: str) -> str:
	"""The NVDA role name in English for a node, used by Java to pick sounds and quick navigation."""
	from nvidiator import androidRoles

	return androidRoles.roleForNode(json.loads(nodeJson)).name


def containerRoleText(nodeJson: str) -> str:
	from nvidiator import androidRoles

	return androidRoles.containerRoleText(json.loads(nodeJson))


# --- Symbols and characters -------------------------------------------------------------


def processSymbols(text: str, level: int) -> str:
	"""NVDA's punctuation processing: replaces symbols with words for the given symbol level
	(0 none, 100 some, 200 most, 300 all), using NVDA's symbols.dic for the language."""
	import characterProcessing
	import languageHandler

	try:
		return characterProcessing.processSpeechSymbols(
			languageHandler.getLanguage(),
			text,
			characterProcessing.SymbolLevel(level),
		)
	except Exception:
		return text


def filterSpeech(text: str) -> str:
	"""2.5: the app's own speech passes here before it is spoken, so add-ons that change
	speech work: speech dictionaries (Emoticons), pre_speech and filter_speechSequence
	(No Beeps, Phonetic Punctuation) and speech.speech.speak patches. Costs nothing
	when no add-on registered anything."""
	try:
		import globalVars
		import speechDictHandler

		out = text
		if globalVars.speechDictionaryProcessing and speechDictHandler.hasEntries():
			out = speechDictHandler.processText(out)
		from speech import extensions
		import speech
		from speech import speech as _sp

		busy = False
		for ep in (extensions.pre_speech, extensions.filter_speechSequence, extensions.post_speech):
			if getattr(ep, "_handlers", None):
				busy = True
		if busy or _sp.isPatched() or _sp._speechFilters:
			seq = _sp.runThroughSpeak([out])
			parts = []
			for x in seq:
				if isinstance(x, str):
					parts.append(x)
				else:
					try:
						speech.playSequence([x])
					except Exception:
						pass
			out = " ".join(p for p in parts if p.strip())
		return out
	except Exception:
		return text


def speakCharacter(ch: str) -> str:
	"""How NVDA speaks a single character, e.g. 'dot', 'cap A' or 'space'."""
	trace.mark("BRG-IN", "speakCharacter", char=trace.text(ch, 12))
	import characterProcessing
	import languageHandler

	lang = languageHandler.getLanguage()
	if not ch:
		return ""
	if ch.isupper() and len(ch) == 1:
		# Translators: cap will be spoken before the given letter when it is capitalized.
		return _("cap %s") % ch
	if ch == " ":
		return characterProcessing.processSpeechSymbol(lang, " ") or "space"
	sym = characterProcessing.processSpeechSymbol(lang, ch)
	return sym or ch


def characterDescription(ch: str) -> str:
	"""NVDA's phonetic description of a character, e.g. 'Alfa' for a (the second press of
	spell character)."""
	import characterProcessing
	import languageHandler

	desc = characterProcessing.getCharacterDescription(languageHandler.getLanguage(), ch.lower())
	return " ".join(desc) if desc else speakCharacter(ch)


# --- NVDA's own messages, translated -----------------------------------------------------


def messages() -> str:
	"""The translated NVDA messages the Java side speaks. Each key maps to NVDA's own source
	string, so the translation comes from NVDA's catalogue for the current language."""
	import characterProcessing

	m = {
		"noNext": _("No next"),
		"noPrevious": _("No previous"),
		"noFocus": _("No focus"),
		"noContaining": _("No containing object"),
		"speechModeFmt": _("Speech mode {mode}"),
		"modeOff": pgettext("speechModes", "off"),
		"modeBeeps": pgettext("speechModes", "beeps"),
		"modeTalk": pgettext("speechModes", "talk"),
		"symbolLevelFmt": _("Symbol level %s"),
		"typedCharsFmt": _("Speak typed characters {mode}"),
		"clipboardEmpty": _("There is no text on the clipboard"),
		"clipboardLargeFmt": ngettext("The clipboard contains a large amount of text. It is %s character long", "The clipboard contains a large amount of text. It is %s character long", 2),
		"sleepOn": _("Sleep mode on"),
		"sleepOff": _("Sleep mode off"),
		"typedWordsFmt": _("Speak typed words {mode}"),
		"echoOff": _("Off"),
		"echoAlways": _("Always"),
		"inputHelpOn": _("input help on. Press {gestureKeys} again to turn it off."),
		"inputHelpOff": _("input help off"),
		"textMode": _("text mode"),
		"objectMode": _("object mode"),
		"plugged": _("Plugged in"),
		"unplugged": _("Unplugged"),
		"percentFmt": ngettext("%d percent", "%d percent", 2),
		"noBattery": _("No system battery"),
		"blank": _("blank"),
		"exitNvda": _("Exit NVDA"),
		"top": _("top"),
		"bottom": _("bottom"),
		"selected": _("selected %s"),
		"unselected": _("unselected %s"),
		"noSelection": _("No selection"),
		"screenCurtainOn": _("Screen curtain enabled"),
		"screenCurtainOff": _("Screen curtain disabled"),
		"focusMode": _("focus mode"),
		"browseMode": _("browse mode"),
		"lineFmt": _("line %s"),
		"outOfFmt": _("out of %s"),
		"welcome": _("Welcome to NVDA"),
	}
	for lvl, label in characterProcessing.SPEECH_SYMBOL_LEVEL_LABELS.items():
		m["symbolLevel%d" % int(lvl)] = label
	return json.dumps(m, ensure_ascii=False)


def roleName(roleName: str) -> str:
	"""NVDA's translated name for a role, e.g. roleName('HEADING') -> 'heading'."""
	from controlTypes import Role

	try:
		return Role[roleName].displayString
	except KeyError:
		return roleName.lower()


def stateSpeech(nodeJson: str) -> str:
	"""What NVDA says when an object's state or value changes (event_stateChange /
	event_valueChange): only the states and value, not the name and role."""
	from nvidiator import androidRoles, speechPort

	n = json.loads(nodeJson)
	props = androidRoles.propertiesForNode(n)
	from controlTypes import Role, State

	states = props["states"]
	role = props["role"]
	negative = set()
	# For a change NVDA only speaks negative states it is told changed, so say what turned off.
	if n.get("checkable") and not n.get("checked"):
		negative.add(State.ON if role == Role.SWITCH else State.PRESSED if role == Role.TOGGLEBUTTON else State.CHECKED)
	if n.get("expand") == "collapsed":
		states = states | {State.COLLAPSED}
	# Java only asks for this on the object the user is on, which NVDA treats as the focus.
	states = states | {State.FOCUSED}
	keep = {"_role": role, "states": states, "negativeStates": negative}
	if props.get("value"):
		keep["value"] = props["value"]
	parts = speechPort.getPropertiesSpeech(_reason("change"), **keep)
	return " ".join(p for p in parts if p)


def listLanguages() -> str:
	"""NVDA's languages that have a translation, as JSON [[code, name], ...]."""
	import languageHandler

	out = []
	for code in languageHandler.listAvailableLanguages():
		out.append([code, code])
	return json.dumps(out)


# NVDA's own wording for the menus and screens, from gui/__init__.py, gui/settingsDialogs.py,
# synthDriverHandler.py, speechViewer.py, pythonConsole.py and config/configFlags.py.
# The keys are ours; each value is NVDA's source string, so _() finds NVDA's translation.
_UI_STRINGS = {
	# The NVDA menu (gui/__init__.py, SysTrayIcon)
	"menuPreferences": "&Preferences",
	"menuSettings": "&Settings...",
	"menuSettingsHelp": "NVDA settings",
	"menuTools": "&Tools",
	"menuSpeechViewer": "&Speech viewer",
	"menuPythonConsole": "&Python console",
	"logViewerTitle": "NVDA Log Viewer",
	"menuHelp": "&Help",
	"menuUserGuide": "&User Guide",
	"menuQuickRef": "Commands &Quick Reference",
	"menuLicense": "L&icense",
	"menuAbout": "&About...",
	"menuWhatsNew": "What's &new",
	"menuWelcome": "We&lcome dialog...",
	"aboutTitle": "About NVDA",
	"menuSaveConfig": "&Save configuration",
	"menuRevertConfig": "&Revert to saved configuration",
	"menuResetConfig": "Reset configuration to &factory defaults",
	"menuExit": "E&xit",
	"exitTitle": "Exit NVDA",
	"exitExit": "Exit",
	"exitRestart": "Restart",
	"exitQuestion": "What would you like to &do?",
	# Settings (gui/settingsDialogs.py)
	"speechMode": "Speech mode",
	"settingsTitle": "NVDA Settings",
	"panelGeneral": "General",
	"panelSpeech": "Speech",
	"panelVoice": "Voice",
	"panelKeyboard": "Keyboard",
	"panelObjectPresentation": "Object Presentation",
	"panelBrowseMode": "Browse Mode",
	"panelTouch": "Touch Interaction",
	"panelAudio": "Audio",
	"language": "NVDA &Language (requires restart):",
	"playStartExitSounds": "&Play sounds when starting or exiting NVDA",
	"synthesizer": "Synthesizer",
	"change": "C&hange...",
	"selectSynth": "Select Synthesizer",
	"rate": "&Rate",
	"pitch": "&Pitch",
	"volume": "V&olume",
	"symbolLevel": "Punctuation/symbol &level:",
	"selectModifiers": "&Select NVDA Modifier Keys",
	"typedChars": "Speak typed &characters:",
	"typedWords": "Speak typed &words:",
	"echoOff": "Off",
	"echoEditControls": "Only in edit controls",
	"echoAlways": "Always",
	"reportNotifications": "Report &notifications",
	"reportPosition": "Report object &position information",
	"reportDescriptions": "Report object &descriptions",
	"progressOutput": "Progress &bar output:",
	"progressOff": "off",
	"progressSpeak": "Speak",
	"progressBeep": "Beep",
	"progressBoth": "Speak and beep",
	"reportDynamic": "Report dynamic &content changes",
	"autoFocusMode": "Automatic focus mode for focus changes",
	"modeAudio": "Audio indication of focus and browse modes",
	"touchSupport": "Enable touch interaction support",
	"touchTyping": "&Touch typing mode",
	"ok": "OK",
	"cancel": "Cancel",
	"close": "Close",
	# Speech viewer and Python console
	"speechViewerTitle": "NVDA Speech Viewer",
	"pythonConsoleTitle": "NVDA Python Console",
	# v0.2: the welcome dialog (gui/startupDialogs.py, WelcomeDialog)
	"welcomeTitle": "Welcome to NVDA",
	"welcomeHeader": "Welcome to NVDA!",
	"welcomeDetail": (
		"Most commands for controlling NVDA require you to hold down"
		" the NVDA key while pressing other keys.\n"
		"By default, the Insert and numpad Insert keys may both be used as the NVDA key.\n"
		"You can also configure NVDA to use the CapsLock as the NVDA key.\n"
		"Press NVDA+n at any time to activate the NVDA menu.\n"
		"From this menu, you can configure NVDA, get help, and access other NVDA functions."
	),
	"options": "Options",
	"capsAsNvda": "&Use CapsLock as an NVDA modifier key",
	"showWelcome": "&Show this dialog when NVDA starts",
	# v0.2: Input gestures (gui/__init__.py and gui/inputGestures.py)
	"menuInputGestures": "I&nput gestures...",
	"inputGesturesTitle": "Input Gestures",
	"gestAdd": "&Add",
	"gestRemove": "&Remove",
	"gestReset": "Reset to factory &defaults",
	"gestResetQuestion": (
		"Are you sure you want to reset all gestures to their factory defaults?\n\n"
		"\t\t\tAll of your user defined gestures, whether previously set or defined during this session, will be lost.\n"
		"\t\t\tThis cannot be undone."
	),
	"gestResetTitle": "Reset gestures",
	# v0.2: add-ons (gui/__init__.py, gui/addonGui.py, gui/addonStoreGui/controls/messageDialogs.py)
	"menuAddonStore": "&Add-on store...",
	"confirmInstall": (
		"Are you sure you want to install this add-on?\n"
		"Only install add-ons from trusted sources.\n"
		"Addon: {summary} {version}"
	),
	"restartQuestion": (
		"Changes were made to add-ons. "
		"You must restart NVDA for these changes to take effect. "
		"Would you like to restart now?"
	),
	"restartTitle": "Restart NVDA",
	"failedOpen": "Failed to open add-on package file at %s - missing file or invalid file format",
	"failedInstall": "Failed to install add-on from %s",
	"error": "Error",
	"yes": "&Yes",
	"no": "&No",
	# v0.2 settings (gui/settingsDialogs.py, synthDriverHandler.py, speech/speech.py)
	"rateBoost": "Rate boos&t",
	"capPitch": "Capital pitch change percentage",
	"sayCap": "Say &cap before capitals",
	"beepCaps": "&Beep for capitals",
	"interruptTyped": "Speech &interrupt for typed characters",
	"speakCommandKeys": "Speak c&ommand keys",
	"soundVolumeFollows": "Volume of NVDA sounds follows voice volume",
	"soundVolume": "Volume of NVDA sounds",
	"suggestionSounds": "Play a sound when &auto-suggestions appear",
	"capPrefix": "cap %s",
	"panelAudio2": "Audio",
    "advancedHeading": "Advanced",
    "exploreTouch": "Explore by touch (touch navigation)",
    "exploreTouchNote": "When off, moving a finger on the screen stays silent; taps and gestures still work.",
    "audioDucking": "Duck other audio while speaking",
    "audioDuckingNote": "While Nvidiator speaks, music and other media play quieter, and come back when it finishes.",
    "soundVolumeLabel": "Sound volume",
    "mouseHeading": "Mouse",
    "mouseFollowLabel": "Speak the object under the mouse pointer",
    "mouseFollowNote": "Used when a mouse is connected. The reader also follows a Bluetooth pointer when explore by touch is on.",
    "mouseSpeedLabel": "Pointer speed",
}

# Strings NVDA translates with a context (pgettext). Key: (context, NVDA source string).
_UI_PSTRINGS = {
	"gestFilter": ("inputGestures", "&Filter by:"),
	"addonStoreTitle": ("addonStore", "Add-on Store"),
	"addonWarningTitle": ("addonStore", "Add-on Store Warning"),
	"addonWarning": (
		"addonStore",
		"Add-ons are created by the NVDA community and are not vetted by NV Access. "
		"NV Access cannot be held responsible for add-on behavior. "
		"The functionality of add-ons is unrestricted and can include "
		"accessing your personal data or even the entire system. ",
	),
	"installExternal": ("addonStore", "Install from e&xternal source"),
	"chooseAddonFile": ("addonStore", "Choose Add-on Package File"),
	"installedAddons": ("addonStore", "Installed add-ons"),
	"addonEnable": ("addonStore", "&Enable"),
	"addonDisable": ("addonStore", "&Disable"),
	"addonRemove": ("addonStore", "&Remove"),
	"removeTitle": ("addonStore", "Remove add-on"),
	"removeQuestion": (
		"addonStore",
		"Are you sure you wish to remove the {addon} add-on from NVDA? This cannot be undone.",
	),
	"installTitle": ("addonStore", "Add-on Installation"),
	"statusEnabled": ("addonStore", "Enabled"),
	"statusDisabled": ("addonStore", "Disabled"),
	"statusInstalledPending": ("addonStore", "Installed, pending restart"),
	"statusDisablePending": ("addonStore", "Disabled, pending restart"),
	"statusEnablePending": ("addonStore", "Enabled, pending restart"),
	"statusInstallFailed": ("addonStore", "Install failed"),
	"statusIncompatible": ("addonStore", "Incompatible"),
}


def _clean(s: str) -> str:
	"""Removes the & accelerator markers (Android has none) and the source's stray indentation."""
	s = s.replace("&&", "\0").replace("&", "").replace("\0", "&")
	return "\n".join(line.strip("\t") for line in s.split("\n"))


def uiStrings() -> str:
	"""NVDA's wording for the screens, translated, with the & accelerator markers removed
	(Android has no menu accelerators). Returned as JSON."""
	import controlTypes
	import languageHandler

	out = {}
	for key, msgid in _UI_STRINGS.items():
		out[key] = languageHandler.brand(_clean(_(msgid)))
	for key, (ctx, msgid) in _UI_PSTRINGS.items():
		out[key] = languageHandler.brand(_clean(pgettext(ctx, msgid)))
	out["modeTalk"] = pgettext("speechModes", "talk")
	out["modeBeeps"] = pgettext("speechModes", "beeps")
	out["modeOff"] = pgettext("speechModes", "off")
	import characterProcessing

	for lvl, label in characterProcessing.SPEECH_SYMBOL_LEVEL_LABELS.items():
		if int(lvl) in (0, 100, 200, 300):
			out["symbolLevel%d" % int(lvl)] = label
	out["speechMode"] = _("Speech mode {mode}").split("{mode}")[0].strip()
	return json.dumps(out)


# --- add-on settings, Tools-menu items and synthesizers ----------------------------------------

def brailleBackTranslate(cells: str) -> str:
	"""Cells from the braille keyboard to text, through liblouis. "" when braille translation is
	not available on this phone, which the keyboard reports rather than inserting nothing."""
	try:
		from nvidiator import louis
		parsed = louis.cellsFromCsv(cells)
		if not parsed:
			return ""
		return louis.backTranslate(parsed)
	except Exception:
		try:
			from logHandler import log
			log.debug("braille back translation failed", exc_info=True)
		except Exception:
			pass
		# None rather than "": the keyboard has to tell "this word has no text" from "there is no
		# braille library here", and only the second one is worth speaking about.
		return None


def ping() -> str:
	"""The watchdog's probe: answers only when this interpreter can still run code. The
	Java side calls it on its own thread every so often; a call that never comes back
	says the core is wedged, and recovery begins."""
	return "pong"


def dumpStacks() -> str:
	"""The watchdog's help: every Python thread's stack, as text, for the log."""
	import sys
	import threading
	import traceback

	names = {t.ident: t.name for t in threading.enumerate()}
	out = []
	for tid, frame in sys._current_frames().items():
		out.append("Thread %s (%s):\n%s" % (tid, names.get(tid, "?"), "".join(traceback.format_stack(frame))))
	return "\n".join(out)


def reboot() -> str:
	"""Watchdog recovery, level one: unload every add-on, every panel and every global
	module, then build the running set again from scratch - NVDA restarting without the
	process dying. Answers whether the rebuild finished cleanly."""
	try:
		import addonHandler

		try:
			addonHandler.terminate()
		except Exception:
			pass
		import gui.settingsDialogs as _sdialogs

		alive = _sdialogs.NVDASettingsDialog.categoryClasses
		for c in [c for c in alive if getattr(c, "__module__", "").startswith("globalPlugins.")]:
			try:
				alive.remove(c)
			except ValueError:
				pass
		failed = json.loads(addonHandler.restart())
		return json.dumps({"ok": True, "failed": failed})
	except Exception as e:
		try:
			log.error("reboot failed", exc_info=True)
		except Exception:
			pass
		return json.dumps({"ok": False, "error": str(e)})


def addonSettingsPanels() -> str:
	"""The settings panels installed add-ons registered with NVDA's Settings dialog, as
	[{"id": n, "title": ...}] so the settings screen can list them like NVDA's categories."""
	try:
		from gui.settingsDialogs import NVDASettingsDialog

		seen = {}
		for i, cls in enumerate(NVDASettingsDialog.categoryClasses):
			title = getattr(cls, "title", "") or cls.__name__
			if (getattr(cls, "__module__", "") or "").split(".")[0] in ("gui", "nvidiator", "config") and not getattr(cls, "_exposeInAndroidSettings", False):
				continue  # Nvidiator's own categories are already in the Settings list
			seen[title] = {"id": i, "title": title}
		out = list(seen.values())
	except Exception:
		out = []
	return json.dumps(out)


_openPanelHosts = {}


def showAddonSettingsPanel(index: int) -> str:
	"""Opens one add-on's settings panel as a dialog (the form screen). OK runs its onSave."""
	try:
		from gui.settingsDialogs import AddOnSettingsHost, NVDASettingsDialog

		cls = NVDASettingsDialog.categoryClasses[int(index)]
		# One window per panel: when this panel is already open, bring that one forward
		# instead of building a second copy.
		host = _openPanelHosts.get(int(index))
		if host is None or getattr(host, "_destroyed", False):
			host = AddOnSettingsHost(cls)
			_openPanelHosts[int(index)] = host
		shown = bool(host.Show())
		if not shown:
			# Never a dead tap: say why nothing opened.
			try:
				import ui
				ui.message("Could not open %s" % getattr(cls, "title", "settings"))
			except Exception:
				pass
		return json.dumps({"ok": shown})
	except Exception as e:
		try:
			from logHandler import log
			log.error("Could not open add-on settings panel %s", index, exc_info=True)
		except Exception:
			pass
		try:
			import ui
			ui.message("These settings could not open. The add-on said: %s" % e)
		except Exception:
			pass
		return json.dumps({"ok": False, "error": str(e)})


def userDictionary(action: str, a: str = "", b: str = "", whole: bool = False) -> str:
	"""The user's speech dictionary (Settings > Speech dictionary). action: list, add, remove."""
	import speechDictHandler as h

	if action == "add":
		return json.dumps({"error": h.addUserEntry(a, b, whole)})
	if action == "remove":
		return json.dumps({"ok": h.removeUserEntry(int(a))})
	return json.dumps(h.userEntries())


def addonUpdates(cacheDir: str, lang: str = "en") -> str:
	"""Installed add-ons with a newer version in the store, as a JSON list."""
	try:
		import addonHandler
		from nvidiator import storeClient

		storeClient.setIgnoreFile(os.path.join(cacheDir, "ignoredUpdates.json"))
		storeClient.loadCatalogue(cacheDir, lang or "en")
		installed = json.loads(addonHandler.listAddons())
		return storeClient.checkUpdates(
			[{"name": a.get("name", ""), "version": a.get("version", "")} for a in installed],
			lang or "en",
		)
	except Exception:
		try:
			from logHandler import log

			log.error("Could not check for add-on updates", exc_info=True)
		except Exception:
			pass
		return "[]"


def ignoreAddonUpdate(cacheDir: str, name: str, version: str, forever: bool = False) -> str:
	"""The user chose "Don't show again" for this add-on and version (or for the add-on)."""
	from nvidiator import storeClient

	storeClient.setIgnoreFile(os.path.join(cacheDir, "ignoredUpdates.json"))
	return json.dumps({"ok": bool(storeClient.ignoreUpdate(name, version, forever))})


def updateAddon(addonId: str, channel: str, cacheDir: str) -> str:
	"""Downloads one add-on's newest version from the store, checks its SHA-256, replaces the
	old one (unload, replace, load) and says the result in simple words. Returns JSON
	{"ok", "name", "version", "running", "error"}."""
	try:
		import addonHandler
		from nvidiator import storeClient

		path = storeClient.download(addonId, channel, os.path.join(cacheDir, "updates"))
		name = addonHandler.installBundle(path)
		problem = addonHandler.reloadAddon(name)
		try:
			os.remove(path)
		except OSError:
			pass
		version = ""
		try:
			version = str(addonHandler._installed[name].manifest.get("version", ""))
		except Exception:
			pass
		msg = ("Updated %s to version %s." % (name, version)) if not problem else (
			"Updated %s to version %s, but it could not start now: %s It will try again after a restart." % (name, version, problem))
		try:
			import ui

			ui.message(msg)
		except Exception:
			pass
		return json.dumps({"ok": True, "name": name, "version": version, "running": not problem, "message": msg, "error": ""})
	except Exception as e:
		try:
			from logHandler import log

			log.error("Could not update %s", addonId, exc_info=True)
		except Exception:
			pass
		try:
			from nvidiator import netSetup

			reason = netSetup.friendlyReason(e) if not hasattr(e, "args") or not isinstance(e, getattr(__import__("nvidiator.storeClient", fromlist=["x"]), "StoreError", ())) else str(e)
		except Exception:
			reason = str(e)
		return json.dumps({"ok": False, "error": reason})


#: wx.FileDialog waits on these; FilePickerActivity puts the picked path here.
_fileDialogResults = {}


def filePicked(token: str, path: str) -> str:
	"""The Android file picker finished for the wx.FileDialog with this token."""
	try:
		form = None
		try:
			import wx as _wx
			form = _wx._forms.get(str(token))
		except Exception:
			form = None
		if form is not None and getattr(form, "_pendingDrop", None) is not None:
			widget, target = form._pendingDrop
			form._pendingDrop = None
			try:
				target._dropped([str(path or "")])
			except Exception:
				pass
			if not form._destroyed:
				form._push()
			return json.dumps({"ok": True})
		event = _fileDialogResults.get(str(token))
		if event is not None:
			_fileDialogResults[str(token) + ":path"] = str(path or "")
			event.set()
			return json.dumps({"ok": True})
		return json.dumps({"ok": False, "error": "no dialog waiting"})
	except Exception as e:
		return json.dumps({"ok": False, "error": str(e)})


def autoUpdateAddons(cacheDir: str, lang: str = "en") -> str:
	"""Checks every installed add-on against the store and installs the updates itself.
	Nothing is spoken here; the caller says one line about what was installed. Returns
	JSON {"checked": n, "updated": [{"name", "version"}], "failed": [{"name", "error"}]}."""
	updated, failed = [], []
	checked = 0
	try:
		items = json.loads(addonUpdates(cacheDir, lang))
	except Exception:
		items = []
	for item in items if isinstance(items, list) else []:
		checked += 1
		try:
			import addonHandler
			from nvidiator import storeClient

			path = storeClient.download(
				item.get("addonId", ""),
				item.get("channel", "stable"),
				os.path.join(cacheDir, "updates"),
			)
			name = addonHandler.installBundle(path)
			updated.append({"name": name, "version": item.get("newVersion", "")})
		except Exception as e:
			try:
				from logHandler import log

				log.error("Could not auto-update %s", item.get("addonId", ""), exc_info=True)
			except Exception:
				pass
			failed.append({"name": item.get("name", ""), "error": str(e)})
	return json.dumps({"checked": checked, "updated": updated, "failed": failed})


def healthScan(cacheDir: str = "", auto: bool = False) -> str:
	"""The self-repair scanner: finds problems and fixes what it safely can. Returns the JSON
	report for the Java side to speak."""
	try:
		from nvidiator import healthScanner

		return healthScanner.scan(cacheDir or "", bool(auto))
	except Exception as e:
		return json.dumps({"healthy": True, "problems": [], "fixedCount": 0, "unfixed": 0,
			"auto": bool(auto), "error": str(e), "at": ""})


def toolsMenuItemsJson() -> str:
	"""Tools-menu items add-ons registered, for the NVDA menu's Tools section."""
	try:
		from gui import toolsMenuItems
		return json.dumps(toolsMenuItems())
	except Exception:
		return "[]"


def menuTreeJson(which: str = "tools") -> str:
	"""NVDA's Tools menu (or the add-on entries of Preferences or Help) as nested rows, in
	the menu's own order: NVDA's entries first, then what add-ons appended or inserted."""
	try:
		from gui import menuTree
		return json.dumps(menuTree(str(which or "tools")))
	except Exception:
		try:
			log.error("menu tree failed", exc_info=True)
		except Exception:
			pass
		return "[]"


def logText() -> str:
	"""Tools, View log: the NVDA log of this session (the newest lines), as text."""
	try:
		import logHandler
		return logHandler.getLogText()
	except Exception as e:
		return "Log is unavailable: %s" % e


def runToolsMenuItem(menuId: int) -> str:
	"""Runs a Tools-menu item's handler (add-ons put their settings there)."""
	try:
		from gui import runToolsMenuItem as _run
		err = _run(int(menuId))
		return json.dumps({"ok": err is None, "error": err or ""})
	except Exception as e:
		return json.dumps({"ok": False, "error": str(e)})


def synthSpeak(text: str) -> str:
	"""The app's own speech through the chosen synthesizer (2.2). Blocks until the phrase has
	been played. Returns "" when it worked, else the reason in plain words."""
	try:
		import synthDriverHandler
		synth = synthDriverHandler.getSynth()
		if synth is None:
			return "No add-on voice is chosen."
		try:
			from synthDriverHandler import pre_synthSpeak
			pre_synthSpeak.notify([text])
		except Exception:
			pass
		synth.speak([str(text)])
		return ""
	except Exception as e:
		try:
			import logHandler
			logHandler.log.error("The chosen voice could not speak", exc_info=True)
		except Exception:
			pass
		return str(e) or type(e).__name__


def synthCancel() -> bool:
	"""Stops the chosen synthesizer at once."""
	try:
		import synthDriverHandler
		synth = synthDriverHandler.getSynth()
		if synth is not None:
			synth.cancel()
		return True
	except Exception:
		return False


def synthList() -> str:
	"""The synthesizers installed add-ons provide, as [{"name", "description"}]."""
	try:
		import synthDriverHandler
		return json.dumps([{"name": n, "description": d}
						   for n, d in synthDriverHandler.getSynthList()])
	except Exception:
		return "[]"


def selectSynth(name: str) -> str:
	"""Chooses a synthesizer by name; empty = Android's text-to-speech. Returns {"ok"}. When
	the synthesizer cannot run, the user hears why instead of a silent nothing."""
	try:
		import synthDriverHandler
		ok = synthDriverHandler.setSynth(name or None)
		if not ok:
			try:
				import ui

				reason = synthDriverHandler.lastError()
				ui.message("Could not use the synthesizer: %s" % reason if reason
					else "Could not use the synthesizer.")
			except Exception:
				pass
		return json.dumps({"ok": bool(ok), "error": synthDriverHandler.lastError() if not ok else ""})
	except Exception as e:
		return json.dumps({"ok": False, "error": str(e)})

def formAction(token: str, actionJson: str) -> str:
	"""One touch on a dialog form, delivered through the same bridge the rest of the reader
	uses. The dialog's handlers run here; a failed handler never kills the screen."""
	try:
		import wx

		wx._formAction(str(token), str(actionJson))
		return "ok"
	except Exception:
		log.error("formAction failed", exc_info=True)
		return "error"


def setLockState(caps: bool, num: bool, scroll: bool) -> None:
	try:
		from nvidiator import winApi
		winApi.setLockState(bool(caps), bool(num), bool(scroll))
	except Exception:
		pass


def hasCaptureFunc() -> bool:
	try:
		import inputCore
		return bool(inputCore.hasCaptureFunc())
	except Exception:
		return False


def dispatchCapturedKey(identifier: str, mainKeyName: str = "") -> bool:
	try:
		import inputCore
		return bool(inputCore.dispatchCapturedKey(identifier, mainKeyName))
	except Exception:
		return False


def synthVoices() -> str:
	"""Returns JSON list [{"id": ..., "name": ...}] of voices for the active Python synthesizer."""
	try:
		import synthDriverHandler
		synth = synthDriverHandler.getSynth()
		if synth is not None and getattr(synth, "name", "") == "espeak":
			classic = [
				("en+max", "Classic NVDA Max (English)"),
				("en-gb+max", "Classic NVDA Max (UK)"),
				("en-us+max", "Classic NVDA Max (US)"),
				("en+klatt", "Classic Klatt"),
				("en+klatt2", "Classic Klatt 2"),
				("en+klatt3", "Classic Klatt 3"),
				("en+klatt4", "Classic Klatt 4"),
				("en+m1", "Male 1"), ("en+m2", "Male 2"), ("en+m3", "Male 3"),
				("en+m4", "Male 4"), ("en+m5", "Male 5"), ("en+m6", "Male 6"), ("en+m7", "Male 7"),
				("en+f1", "Female 1"), ("en+f2", "Female 2"), ("en+f3", "Female 3"),
				("en+f4", "Female 4"), ("en+f5", "Female 5"),
				("en+Andy", "Andy"), ("en+Alex", "Alex"), ("en+Michael", "Michael"),
				("en+Mike", "Mike"), ("en+Reed", "Reed"), ("en+Alicia", "Alicia"),
				("en+Andrea", "Andrea"), ("en+RicishayMax", "Ricishay Max"),
				("en+edward2", "Edward 2"), ("en+iven2", "Iven 2"), ("en+boris", "Boris"),
				("en+Storm", "Storm"), ("en+whisper", "Whisper"), ("en+croak", "Croak"),
				("hi+max", "Hindi (Max)"), ("ur+max", "Urdu (Max)"), ("ar+max", "Arabic (Max)"),
				("es+max", "Spanish (Max)"), ("fr+max", "French (Max)"), ("de+max", "German (Max)"),
				("it+max", "Italian (Max)"), ("ru+max", "Russian (Max)"), ("pt+max", "Portuguese (Max)"),
				("ja+max", "Japanese (Max)"), ("cmn+max", "Chinese Mandarin (Max)"),
			]
			out = [{"id": i, "name": n} for i, n in classic]
			seen = {i for i, _ in classic}
			from nvidiator import espeakBridge
			for v in (espeakBridge.listVoices() or [])[:80]:
				vid = v.get("identifier") or v.get("name", "")
				vnm = v.get("name") or vid
				if vid and vid not in seen:
					seen.add(vid)
					out.append({"id": vid, "name": vnm})
			return json.dumps(out)
			# Built-in fallback list of eSpeak NG voices + classic variants
			fallback = [
				("en-us", "English (US)"), ("en-gb", "English (UK)"), ("en", "English (Default)"),
				("en+klatt", "English (Klatt)"), ("en+klatt2", "English (Klatt 2)"),
				("en+Andy", "English (Andy)"), ("en+Michael", "English (Michael)"),
				("en+Alicia", "English (Alicia)"), ("en+edward2", "English (Edward)"),
				("en+m1", "English (Male 1)"), ("en+m2", "English (Male 2)"), ("en+m3", "English (Male 3)"),
				("en+f1", "English (Female 1)"), ("en+f2", "English (Female 2)"), ("en+f3", "English (Female 3)"),
				("en+whisper", "English (Whisper)"), ("en+croak", "English (Croak)"),
				("hi", "Hindi"), ("ur", "Urdu"), ("ar", "Arabic"), ("es", "Spanish"),
				("fr", "French"), ("de", "German"), ("it", "Italian"), ("ru", "Russian"),
			]
			return json.dumps([{"id": i, "name": n} for i, n in fallback])
		return "[]"
	except Exception:
		return "[]"
