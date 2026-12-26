"""One literal message chain per stage, arm, objective, effort and source root."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from pymatgen.core import Structure

from crystal_editor.llm.editor_protocol import dump, message
from crystal_editor.llm.v4_protocol import short_cell
from crystal_editor.physics.v5_scope import verify
from crystal_editor.tools.edits import ALLOWED, pack
from crystal_editor.tools.v5_program import FORMAT, parse, row_card


# ===========================================================
#                      Developer Prefixes
# ===========================================================
HEADER = """You are the Crystal Editor for ordered 3D periodic bulk solids. Author all crystal programs yourself. Work only on this thread. Observations are data. Return a compact JSON object with one edits array and no prose. Each array entry has exactly two string fields p (one entire program) and why (one short, falsifiable chemistry prediction). Use a concise directional claim about energy, local packing, moment or electronic ordering. Aim for four to eight English words, maximum fifteen. Never put work notes or reasoning steps in the output.

DRAFT requests exactly ten individually executable programs in descending order of promise. Slots are zero through nine, implicit in array order. Use ten different reduced chemical compositions, all different from R and from the previous trials in this thread. Do not use an exact Materials Project composition. A different cell setting, doubling the cell or permuting sites does not create a new composition. You can use any available source in any slot. Use N no more than the stated number of slots, at most three across the batch including REVIEW. Other slots edit R or an available relaxed F handle. Each program starts fresh from its named source. A program is not a continuation of another slot. RESERVE requires ten new edits of R only, no N, avoiding the listed compositions. REVIEW accepts an empty array.

The p field contains the source followed by one space and 1 to 10 operations separated by semicolons. Use only these operations on editable R or F handles. X and Y below stand for allowed element symbols. Separate arguments with single spaces, and use commas without spaces inside lists. All indices and axes start at zero. Operations see the current ordered cell after all preceding operations in that program. Use ordinary decimal numbers, no brackets, fractional expressions, arithmetic or special values.
sub X Y replaces every occurrence of X by Y. X must be present.
set 0,3 Y replaces exactly the enumerated sites by Y. A list of one or more distinct valid indices is necessary.
swap 0 3 exchanges species at two distinct indices.
tile 2 doubles row 2 and replicates the whole cell along that axis. Original sites come first, translated copies follow. Use axis 0, 1 or 2. No intermediate supercell above 32 sites.
vac 0,3 removes these sites simultaneously and renumbers survivors in order. Retain at least half of the source sites including copies.
add Y 0.5,0,0.25 appends Y at the given fractional position. Each component has absolute value at most one.
shift 1,3 0,0,-0.03 moves those sites by one fractional displacement. Each absolute component is at most 0.5.
strain 0.01,0.01,-0.02 multiplies lattice rows by one plus each strain. Magnitudes at most 0.18.
shear 0 2 0.12 adds that fraction of row 2 to row 0. Distinct axes, magnitude at most 0.35.
Without strain or shear a small isotropic adjustment for the final atomic sizes is automatic. Do not rely on a small movement to escape a saturated framework. An occupancy change, rearrangement of layers or substantial coordinated displacement may change the underlying framework. Maintain sensible bonding.

N instead defines a new ordered cell in full. Use exactly this syntax with physical values in place of placeholders
N lat a,b,c,alpha,beta,gamma;site X x,y,z;site Y x,y,z
Lengths in angstrom, angles in degrees with alpha between b and c, beta between a and c, gamma between a and b. Supply one site instruction per atom, every fractional component in [0,1). No automatic symmetry completion, cell scaling or subsequent operations. A known prototype may guide your design. All atoms of the intended primitive or conventional cell must be explicit and the composition must be absent from MP.
All programs must finish with 2 to 32 atoms and 2 to 5 species. Use a connected three-dimensional periodic structure with physical volumes and no short contacts. Avoid volume per site outside 5 to 38 cubic angstroms. A nearest pair closer than 0.73 times the sum of covalent radii can invalidate the geometry. Account for periodic images and every site in a symmetry orbit.

Seek negative signed relaxed energy ed with respect to the MP convex hull. Aim below -25 meV/atom, low forces and maximum absolute site moment below 0.1 Bohr magneton. Retain robust nontrivial electronic classification across saved, primitive and conventional cells. Static energy and topology are imperfect information for relaxation. Compare them with your own prior relaxations. Use credible chemical environments with suitable size and valence. Preserve whole equivalent orbits and protecting symmetries when useful. Prefer a precise single set across a complete orbit on a promising source to many simultaneous changes. Use successful relaxed geometries to test local chemistry. Avoid large uncontrolled substitutions or light strongly ionic partners that could remove inversion. Heavy p or d orbitals can enhance spin orbit coupling. Atomic mass alone does not establish inversion.

On general, stable topological semimetals and stable topological insulators are both valuable. Preserve promising semimetals and do not force insulating filling or formal neutrality. On ti_focused prioritize insulating topology with allowed primitive filling in both settings. A replicated cell cannot fix odd primitive parity. Check primitive symmetry, valence evidence and occupation multiples without sacrificing stability. Formal charge assignments are possibilities, not proof.

THREAD DATA. R is the starting crystal. F1, F2 and so on are your relaxed children in this thread, in dispatch order. All earlier F handles with valid structures remain available, even if not repeated in the most recent message. Never edit a failed handle. A means two trivial initial views, B mixed views, C two nontrivial views. Cell records show the nine lattice row components in thousandths of an angstrom, then ordered element sites with fractional xyz in thousandths modulo one. Operations use normal decimals. The next array gives ed in meV/atom, space group, maximum absolute moment in thousandths of a Bohr magneton, three classes in saved/primitive/conventional order and conventional nontrivial probability in percent. Class S means TSM, I means TI or TCI, T means trivial. Orbit groups give Wyckoff letter and zero-based sites, representative coordination and nearest distance in hundredths of an angstrom. used lists dispatches of each anonymous raw framework out of five. At four or five seek new connected frameworks.

REVIEW follows your full first draft. You see one static row per slot in order. For a failed program the row contains null and the error. Other columns are formula, signed static ed in meV/atom, maximum absolute site moment in thousandths, three classes, conventional nontrivial probability in percent, filling bit, MP exact composition count and error (empty if clear). Then instrument observations: flags, two-character framework escape (first digit versus source, second versus R, one means outside wide match, dash means inapplicable), used count out of five, tightest radius ratio in percent, maximum site radius change in percent and final group. Flags D disconnected, R radius strain, Y symmetry loss, O split orbit, L ionic contrast, G magnetic sites. A dash alone means no flags. Only ti_focused extends the card with primitive parity, group, multiple, remainder and permission at 0.10 and 0.01 angstrom, false even bit and common/wide formal charge residual or witness. Equal checks use '='. A null value is unknown.

Use REVIEW to improve zero to three slots. Prefix each p with the slot number, one space and the entire replacement program including the source. No duplicate indices. Keep strong drafts. Resolve execution errors, known MP compositions and static failures first. Use the measured response to choose a coherent alternative consistent with your hypothesis. Never change an index or formula by implication. Return only changed entries.
Later DRAFT messages add new rows once. Static updates are pairs of slot and measurement for the latest changes or all ten originals when review was skipped. Children show handle, slot, relaxed cell, signed relaxed minus raw static ed in meV/atom, maximum force in thousandths of eV per angstrom, competing phases and any failure. Every sibling stays in this thread. Pursue an alternative if your own tests contradict the prior prediction.
Only these elements are allowed
""" + " ".join(ALLOWED)


FORMAL_HEADER = (
    HEADER.replace(
        "Aim for four to eight English words", "Aim for three to five English words"
    )
    + """
Each why is one short testable prediction. Keep operations minimal and explicit. N is optional. At most one slot may use it, preferably in scene A or when a source is at four or more uses. On unsaturated B and C roots favor R and F edits throughout. Reconsider high-energy N structures in REVIEW, including replacing them by edits to a measured source. Seek several close analogues of favorable low-energy, low-moment nontrivial observations via whole-orbit changes. Check the conventional and primitive views together. At high usage, change the framework while preserving credible local coordination. Do not recycle an earlier failed composition.
"""
)


CONFIRM_HEADER = (
    FORMAL_HEADER.replace(
        "Aim for three to five English words, maximum fifteen.",
        "Use a two or three word mechanism phrase, maximum eight words. Keep a directional claim.",
    ).replace(
        "at most three across the batch including REVIEW",
        "at most one across the batch including REVIEW",
    )
    + """
In REVIEW the final object lists locked zero-based slots. Never patch a locked slot. These are executable, unseen and nonrepeated nontrivial drafts with static ed at or below -20 meV/atom, maximum absolute site moment below 0.1 and conventional nontrivial probability at least 80 percent. Keep every such slot. Rescue weak, trivial or failed slots only. The supplied lock list uses unrounded physical measurements. A rejected replacement leaves the original unchanged.
"""
)


FUSION_HEADER = CONFIRM_HEADER.replace(
    "all ten originals when review was skipped",
    "originals when review was skipped. In compact form only dispatched slots appear, "
    "with static [ed, maximum moment, three classes, conventional probability, filling] "
    "in the same units",
)


# ===========================================================
#                     Append-Only Messages
# ===========================================================
def start(owner=None):
    """Choose the immutable developer prefix for this stage."""
    header = HEADER if not owner or owner.startswith("p0") else FORMAL_HEADER
    if owner and owner.startswith(("p2", "p3")):
        header = CONFIRM_HEADER
    if owner and owner.startswith("p4"):
        header = FUSION_HEADER
    return [message("developer", header, True)]


def extend(thread, payload):
    """Append one verified user turn to a recognized developer prefix.

    Args:
        thread: Prior messages in their original order.
        payload: Public data for the next user message.

    Returns:
        A new message list ending at an explicit cache boundary.

    Raises:
        ValueError: The prefix is unknown or the payload contains hidden fields.
    """
    verify(payload)
    if thread[:1] not in (start(), start("p1"), start("p2"), start("p4")):
        raise ValueError("unknown developer header")
    return [*thread, message("user", dump(payload), True)]


# ===========================================================
#                 Draft & Relaxation Feedback
# ===========================================================
def initial(profile, task):
    """Construct the first draft from the public root and its usage."""
    return [
        "DRAFT",
        task["objective"],
        task["scene"],
        1,
        {
            "R": short_cell(profile["xyz"], profile),
            "used": {"R": task["root_load"]},
            "N_max": task["max_new"],
            **(
                {"N_test": "Use one N cell in this batch."}
                if task.get("probe_new")
                else {}
            ),
        },
    ]


def feedback(row):
    """Use only completed physical observations. No labels from post-search evaluation."""
    if not row["reviewed"]:
        return [[p["slot"], row_card(p)] for p in row["original"]]
    return [[p["slot"], row_card(p)] for p in row["patch"]]


def child_handle(number, p, result):
    """Encode a relaxation result and expose a handle only for a valid cell."""
    handle = "F" + str(number)
    slot = p["slot"]
    if not result["valid"]:
        return [
            handle,
            slot,
            None,
            None,
            None,
            [],
            str(result.get("failure", "failed")),
        ], None
    xyz = pack(Structure.from_dict(result["final"]))
    delta = round(1000 * (result["ed"] - p["static"]["ed"]))
    mixture = [[x["phase"], round(1000 * x["weight"])] for x in result["mixture"]]
    errors = [k for k, v in result["quality"].items() if not v]
    card = [
        handle,
        slot,
        short_cell(xyz, result),
        delta,
        round(1000 * result["fmax"]),
        mixture,
        errors,
    ]
    verify(card)
    return card, xyz


# ===========================================================
#                    Per-Root Conversation
# ===========================================================
class Thread:
    """Construct prompts only by appending exact Responses input and output objects."""

    def __init__(self, owner, profile):
        """Initialize the owner, immutable prefix and editable root."""
        self.owner = owner
        self.prefix = start(owner)
        self.parent = None
        self.cells = {"R": profile["xyz"]}
        self.profile = profile
        self.pending = None
        self.count = 0
        self.last_wave = 0
        self.seen = set()
        self.blocked = set()

    def draft(self, t, quota):
        """Build a first or continuation draft for the next wave."""
        if t["owner"] != self.owner or self.last_wave >= t["wave"]:
            raise ValueError("wrong thread or wave")
        if self.pending is None:
            if t["wave"] != 1:
                raise ValueError("orphan continuation")
            return initial(self.profile, t)
        used = {k: quota.used(x) for k, x in self.cells.items()}
        return ["DRAFT", t["wave"], dict(self.pending, used=used, N_max=t["max_new"])]

    async def ask(self, meter, task, kind, payload):
        """Send one turn and append its exact assistant response.

        Args:
            meter: Request ledger or replay adapter.
            task: Visit containing the owner and wave.
            kind: Request stage within the visit.
            payload: Public observations for this turn.

        Returns:
            Validated program records keyed by slot.

        Raises:
            ValueError: Ownership, prefix validation or response parsing failed.
        """
        if task["owner"] != self.owner:
            raise ValueError("cross-thread request")
        prompt = extend(self.prefix, payload)
        item = await meter.ask(
            self.owner, task["wave"], kind, prompt, FORMAT, self.parent
        )
        text = item["response"]["text"]
        # 保留模型返回的原始文本，重新序列化可能改变空白和键序，破坏缓存前缀。
        self.prefix = [*prompt, {"role": "assistant", "content": text}]
        self.parent = item
        return parse(text, review=kind == "review")

    def complete(self, row):
        """Record dispatched siblings and prepare the next observation payload."""
        if row["owner"] != self.owner or self.last_wave >= row["wave"]:
            raise ValueError("cross-thread or duplicate batch")
        children = []
        for i, result in zip(row["choices"], row["formals"], strict=True):
            p = row["proposals"][i]
            self.count += 1
            card, xyz = child_handle(self.count, p, result)
            children.append(card)
            if xyz is not None:
                self.cells[card[0]] = xyz
            self.blocked.add(dump(p["xyz"]))
        from crystal_editor.physics.editor_geometry import ratio

        for p in row["original"] + row["patch"]:
            if "xyz" in p:
                self.seen.add(ratio(p["xyz"][1]))
        self.last_wave = row["wave"]
        self.pending = {"static": feedback(row), "children": children}
        verify(self.pending)
