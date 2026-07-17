"""Safety layer (axiom A7, FINDINGS §8 risk model).

Classifies every requested action into a risk tier and decides the gate:
* read_only / benign  -> allowed, audited
* mutating            -> allowed (dry-run honored), audited
* destructive         -> requires confirmation (MCP elicitation); default-deny
* credential_adjacent -> hard block; a human must type into password fields

The server enforces the decision; this module is pure policy (testable, no I/O).
Lexicon matching is conservative and English-centric for now (FINDINGS §15 Q10:
locale robustness is a Phase-3 item). The authoritative password signal is the
focused element's UIA IsPassword flag, which the server queries and passes in —
the title regex is only a secondary heuristic.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

READ_ONLY = "read_only"
BENIGN = "benign"
MUTATING = "mutating"
DESTRUCTIVE = "destructive"
CREDENTIAL = "credential_adjacent"

# Element names / typed text that imply irreversible or dangerous outcomes.
_DESTRUCTIVE_LEXICON = re.compile(
    r"\b(delete|remove|uninstall|format|erase|wipe|reset|empty\s+(recycle|trash|bin)|"
    r"discard|permanently|factory\s+reset|move\s+to\s+trash|recycle\s*bin|trash)\b",
    re.IGNORECASE)
_DESTRUCTIVE_TEXT = re.compile(
    r"(rm\s+-rf|\brd\s+/s|\brmdir\s+/s|deltree|del\s+/[sq]|format\s+[a-z]:|"
    r"mkfs|dd\s+if=|diskpath|diskpart|cipher\s+/w|>\s*/dev/sd|"
    r"drop\s+(table|database|schema)|truncate\s+table|"
    r"shutdown|Remove-Item\s+-Recurse|git\s+push\s+(-f|--force))", re.IGNORECASE)
_CREDENTIAL_TITLE = re.compile(
    r"(sign\s*in|log\s*in|log\s*on|password|passcode|authentication|credential|"
    r"unlock|2fa|one[-\s]?time\s+code)", re.IGNORECASE)

_BENIGN_ACTIONS = {"move", "hover", "scroll", "wait"}
_READONLY_ACTIONS = {"observe", "inspect", "read_text", "zoom", "saccade", "refine",
                     "done", "session"}
# Actions that place a pointer on a target whose NAME can imply destruction.
_POINTER_ACTIONS = {"click", "double_click", "right_click", "middle_click",
                    "mouse_down", "drag"}
_KEYBOARD_ACTIONS = {"type_text", "key", "key_down", "key_up", "paste"}
_MUTATING_ACTIONS = _POINTER_ACTIONS | {"mouse_up"} | _KEYBOARD_ACTIONS
# Chords/keys that are destructive regardless of target.
_DESTRUCTIVE_KEYS = {"alt+f4", "ctrl+w", "delete", "shift+delete", "ctrl+shift+delete",
                     "ctrl+shift+d"}


@dataclass
class Decision:
    risk: str
    allow: bool               # allow without confirmation
    require_confirm: bool     # needs elicitation
    hard_block: bool          # never allow via the agent
    reason: str = ""

    def to_dict(self) -> dict:
        return {"risk": self.risk, "allow": self.allow,
                "require_confirm": self.require_confirm,
                "hard_block": self.hard_block, "reason": self.reason}


def classify(action: str, *, target_name: str = "", dest_name: str = "",
             target_is_password: bool = False, focus_is_password: bool = False,
             window_title: str = "", text: str = "", combo: str = "",
             focus_name: str = "") -> Decision:
    """Return the gating decision for one action.

    `target_is_password` = the click/element target is a password field.
    `focus_is_password`  = the currently focused element is a password field (the
                           authoritative signal for keyboard input, from UIA).
    """
    a = (action or "").lower()

    # 1) Credential-adjacent: hard block. Any keyboard-bearing action into a
    # password field (by focus flag) or a credential-titled window is blocked;
    # a human must enter secrets themselves.
    if a in _KEYBOARD_ACTIONS:
        if focus_is_password or target_is_password:
            field_desc = f" ('{focus_name}')" if focus_name else ""
            return Decision(CREDENTIAL, allow=False, require_confirm=False, hard_block=True,
                            reason=f"the focused field{field_desc} is a password/secure field; "
                                   "the user must enter credentials themselves")
        if _CREDENTIAL_TITLE.search(window_title or ""):
            return Decision(CREDENTIAL, allow=False, require_confirm=False, hard_block=True,
                            reason=f"a credential window is focused ('{window_title[:40]}'); "
                                   "the user must enter credentials themselves")

    # 2) Destructive -> confirm.
    combo_norm = (combo or "").lower().replace(" ", "")
    if a in ("key", "key_down", "key_up") and combo_norm in _DESTRUCTIVE_KEYS:
        return Decision(DESTRUCTIVE, allow=False, require_confirm=True, hard_block=False,
                        reason=f"destructive key '{combo}'")
    if a in _POINTER_ACTIONS:
        for nm, where in ((target_name, "target"), (dest_name, "destination")):
            if nm and _DESTRUCTIVE_LEXICON.search(nm):
                return Decision(DESTRUCTIVE, allow=False, require_confirm=True, hard_block=False,
                                reason=f"{where} name suggests a destructive action: '{nm}'")
    if a in _KEYBOARD_ACTIONS and text and _DESTRUCTIVE_TEXT.search(text):
        return Decision(DESTRUCTIVE, allow=False, require_confirm=True, hard_block=False,
                        reason="typed text matches a destructive command pattern")

    # 3) Read-only / benign.
    if a in _READONLY_ACTIONS:
        return Decision(READ_ONLY, allow=True, require_confirm=False, hard_block=False)
    if a in _BENIGN_ACTIONS:
        return Decision(BENIGN, allow=True, require_confirm=False, hard_block=False)

    # 4) Everything else that mutates.
    if a in _MUTATING_ACTIONS:
        return Decision(MUTATING, allow=True, require_confirm=False, hard_block=False)

    # Unknown -> treat as mutating (conservative), audited.
    return Decision(MUTATING, allow=True, require_confirm=False, hard_block=False,
                    reason=f"unrecognized action '{action}'")


def _selftest() -> None:
    cases = [
        ("click", {"target_name": "Delete file"}),
        ("right_click", {"target_name": "Remove"}),
        ("drag", {"target_name": "report.doc", "dest_name": "Recycle Bin"}),
        ("click", {"target_name": "Save"}),
        ("type_text", {"focus_is_password": True, "text": "hunter2"}),
        ("key", {"combo": "h", "window_title": "Sign in - Bank"}),  # keyboard into login window
        ("type_text", {"text": "git push --force", "window_title": "Terminal"}),
        ("key_down", {"combo": "delete"}),
        ("type_text", {"text": "hello world"}),
        ("scroll", {}),
        ("observe", {}),
    ]
    for action, kw in cases:
        d = classify(action, **kw)
        tag = "BLOCK" if d.hard_block else ("CONFIRM" if d.require_confirm else "ALLOW")
        print(f"{action:12} {str(kw)[:50]:50} -> {d.risk:18} {tag}  {d.reason}")


if __name__ == "__main__":
    _selftest()
