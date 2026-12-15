"""The strings of Task 4.1 (§5.2, the refusal record), each a block of the plan, line by line.

The name does not start with `test`, so discovery never runs this module. A
value is a tuple of the block's lines, byte for byte, copied by script from
the plan's fenced blocks. A line that holds `<the refusal>` stands for the
server's own line. `{repo}` fills with `acme/support` in the blocks that name it.
"""

from __future__ import annotations

REFUSED_HELD = (
    "semanticly: Semantic.ly refused the token this computer holds for `{repo}`, so nothing was sent.",
)
REFUSED_HELD_REMEMBER = (
    "semanticly: Semantic.ly refused the token this computer holds for `{repo}`, so nothing was saved.",
)
REMEMBER_UNSAVED = (
    "semanticly: nothing was saved to `{repo}`.",
)
REFUSED_UNRECORDED = (
    "semanticly: Semantic.ly refused the token for `{repo}`, and the plugin could not record that, so it was deleted from the keychain.",
)
REFUSED_KEYCHAIN_SLOW = (
    "semanticly: Semantic.ly refused the token for `{repo}`, and the plugin could not record that. The OS keychain did not answer in time, so the token may still be in the keychain.",
)
REFUSED_UNREAD = (
    "semanticly: the plugin could not read its record of a refused token for `{repo}`, so nothing was sent.",
    "semanticly: the plugin could not read its record of a refused token for `{repo}`, so nothing was saved.",
)
WHOAMI_REFUSED = (
    "semanticly: Semantic.ly refused the token this computer holds for `{repo}`, so its branch was not read.",
    "semanticly: the plugin could not read its record of a refused token for `{repo}`, so its branch was not read.",
)
UNRECORDED_SIGNED_OUT = (
    "semanticly: <the refusal>",
    "semanticly: Semantic.ly refused the token for `acme/support`, and the plugin could not record that, so it was deleted from the keychain.",
    "semanticly: Semantic.ly refused this computer's sign-in at the last token request, so no token was requested for `acme/support`. Run `semanticly login`.",
)
REMEMBER_UNRECORDED_SIGNED_OUT = (
    "semanticly: nothing was saved to `acme/support`.",
    "semanticly: <the refusal>",
    "semanticly: Semantic.ly refused the token for `acme/support`, and the plugin could not record that, so it was deleted from the keychain.",
    "semanticly: Semantic.ly refused this computer's sign-in at the last token request, so no token was requested for `acme/support`. Run `semanticly login`.",
)
REMEMBER_UNRECORDED_SIGNED_OUT_DEFAULT = (
    "semanticly: using acme/support, your organization's default.",
    "semanticly: nothing was saved to `acme/support`.",
    "semanticly: <the refusal>",
    "semanticly: Semantic.ly refused the token for `acme/support`, and the plugin could not record that, so it was deleted from the keychain.",
    "semanticly: Semantic.ly refused this computer's sign-in at the last token request, so no token was requested for `acme/support`. Run `semanticly login`.",
)
ROW_1 = (
    "semanticly: Semantic.ly refused the token this computer holds for `acme/support`, so nothing was saved.",
)
ROW_2 = (
    "semanticly: Semantic.ly refused the token this computer holds for `acme/support`, so nothing was saved.",
    "semanticly: the last token request to Semantic.ly failed, so no token was requested for `acme/support`. Requests start again in about 5 minutes.",
)
ROW_3 = (
    "semanticly: Semantic.ly refused the token this computer holds for `acme/support`, so nothing was saved.",
    "semanticly: Semantic.ly refused this computer's sign-in at the last token request, so no token was requested for `acme/support`. Run `semanticly login`.",
)
ROW_1_DEFAULT = (
    "semanticly: using acme/support, your organization's default.",
    "semanticly: Semantic.ly refused the token this computer holds for `acme/support`, so nothing was saved.",
)
ROW_3_DEFAULT = (
    "semanticly: using acme/support, your organization's default.",
    "semanticly: Semantic.ly refused the token this computer holds for `acme/support`, so nothing was saved.",
    "semanticly: Semantic.ly refused this computer's sign-in at the last token request, so no token was requested for `acme/support`. Run `semanticly login`.",
)
ROW_8_AFTER = (
    "semanticly: using acme/support, your organization's default.",
    "semanticly: nothing was saved to `acme/support`.",
    "semanticly: Semantic.ly refused the token for `acme/support`, so it was deleted from the keychain. The next session start requests a new one.",
)
ROW_10_AFTER = (
    "semanticly: using acme/support, your organization's default.",
    "semanticly: nothing was saved to `acme/support`.",
    "semanticly: <the refusal>",
    "semanticly: Semantic.ly refused the token for `acme/support`, so it was deleted from the keychain. The next session start requests a new one.",
)
ROW_12_DEFAULT_AFTER = (
    "semanticly: using acme/support, your organization's default.",
    "semanticly: nothing was saved to `acme/support`.",
    "semanticly: No token for `acme/support`. Run `semanticly login` in a terminal.",
)
ROW_12_HAND = (
    "semanticly: nothing was saved to `acme/support`.",
    "semanticly: No token for `acme/support`. Run `semanticly init` in a terminal.",
)
