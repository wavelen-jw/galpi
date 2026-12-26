"""Public revision principles shared by the answer guides, independent of any provider."""

EDIT_PURPOSE = (
    "Write the replacement text for just the requested part. Use the surrounding purpose and principles; "
    "leave out template instructions. For wording edits retain the means and roles. When the direction is "
    "too narrow, keep each topic but rethink the means from the overall goal. For each, specify who does "
    "what differently and how their actions change a decision or result. Apply a chosen principle through "
    "actions specific to each topic."
)

_PRESERVE = "Preserve agreed scope, corrections and exclusions through shortening and reformatting."

EDIT_GUIDANCE = f"{EDIT_PURPOSE} {_PRESERVE}"

REDESIGN_GUIDANCE = (
    "For edits, return replacement prose for the requested passage. Locate its filled entries and keep "
    "their scope, scale and structure. Use the rest of the document for purpose and constraints. Leave "
    "out template directions. For wording edits keep the existing means and roles. When the user wants "
    "a change of direction, keep the subjects and redesign how each works. Separate the aim of each "
    "initiative from its current method. You may replace that method. Turn the wider principle into a "
    "different concrete proposal for each subject: whose action can change what, and how will that "
    "change be used in the work itself? Show this in the proposed text. Avoid repeating a generic process. "
    f"{_PRESERVE}"
)
