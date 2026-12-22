# Nvidiator Android: NVTRACE, one line per stage of the pipeline from an accessibility event to
# spoken output.
#
# The point is that a log on its own says how far a piece of speech got, and which stage stopped
# it. Every line starts with NVTRACE, so `grep NVTRACE nvda.log` is the whole story, and each line
# carries the stage, a short detail and key=value fields that are stable enough to read by eye.
#
# Stage names and what reaching each one proves:
#
#   BRG-IN     Java asked Python to describe a node (bridge.describe / describeFocus)
#   BRG-OUT    Python answered with the text (so the object was understood)
#   SPK-PY     Python handed that text to the service (androidApi._speak -> pySpeak)
#   COMPAT-IMP an add-on imported a module Android does not have (lenient module)
#   COMPAT-SHIM an add-on's Windows call was answered by a real shim in winApi (NOT a no-op)
#   COMPAT-STUB an add-on's call reached a stand-in and did nothing
#   COMPAT-MISS a Windows call with no shim and no table entry, answered 0 and recorded
#   COMPAT-NOTE the accountability record: kept against the add-on, or dropped and why
#   COMPAT-REPORT the list the Add-on Store is given for one add-on
#
# Switched on by NVIDIATOR_TRACE=1 in the environment (desktop), or from the Python console on a
# phone: `import nvidiator.trace; nvidiator.trace.enable()`. Markers go to the log at INFO, because
# this port's logHandler.debug is a deliberate no-op and a DEBUG marker would never be seen.
#
# The Java half of the pipeline (EVT, BRG, SPK, TTS, AUD) is marked in Java and is documented in
# docs/compat-trace.md: those stages need a phone to run, and this file only covers the Python
# half, which runs on a desktop.
#
# Part of Nvidiator Android, an unofficial port of NVDA to Android.
# Not affiliated with NV Access. Covered by the GNU General Public License, version 2.

import os
import sys

PREFIX = "NVTRACE"

#: Stages, so a typo is a NameError instead of a log line nobody greps for.
STAGES = frozenset(
	"""
	BRG-IN BRG-OUT SPK-PY
	COMPAT-IMP COMPAT-SHIM COMPAT-STUB COMPAT-MISS COMPAT-NOTE COMPAT-REPORT
	""".split()
)

#: None until something decides: the environment, or enable(). After that it is the answer.
_forced = None


def enabled() -> bool:
	"""True when markers are written. Set by NVIDIATOR_TRACE in the environment, or by enable()
	from the Python console on a phone."""
	global _forced
	if _forced is None:
		value = os.environ.get("NVIDIATOR_TRACE", "")
		_forced = bool(value) and value.strip().lower() not in ("0", "no", "off", "false")
	return _forced


def enable() -> bool:
	"""Turn markers on for this session (Python console: `nvidiator.trace.enable()`)."""
	global _forced
	_forced = True
	return True


def disable() -> bool:
	"""Turn markers off again."""
	global _forced
	_forced = False
	return False


def _log(message: str) -> None:
	try:
		from logHandler import log

		log.info(message)
	except Exception:
		# No logHandler yet (very early import) or a logging failure: the marker must never be
		# the reason something breaks, so it goes to stderr and the caller carries on.
		try:
			sys.stderr.write(message + "\n")
		except Exception:
			pass


def mark(stage: str, detail: str = "", **fields) -> None:
	"""One marker line. Never raises, and costs one attribute read when markers are off."""
	if not enabled():
		return
	if stage not in STAGES:
		raise ValueError("unknown NVTRACE stage %r" % stage)
	parts = [PREFIX, stage, str(detail)]
	for key in fields:
		value = fields[key]
		text = str(value)
		if len(text) > 160:
			text = text[:157] + "..."
		parts.append("%s=%s" % (key, text.replace("\n", " ")))
	_log(" ".join(parts))


def text(value, limit: int = 80) -> str:
	"""A string as a marker field: one line, short, and quoted so an empty answer is visible."""
	text = " ".join(str(value if value is not None else "").split())
	if len(text) > limit:
		text = text[: limit - 3] + "..."
	return repr(text)
