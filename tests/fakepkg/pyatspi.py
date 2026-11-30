"""A pyatspi stand-in, for `tests/test_atspi_host.py` only.

Nothing here talks to a bus: it is the surface `atspi.PyAtspiBackend` touches,
over a fixed tree, so the AT-SPI child process can be started, asked for a
walk, and made to fire an action on a machine with no accessibility bus (and
in CI). Put `tests/fakepkg` on PYTHONPATH and `import pyatspi` resolves here —
which is exactly how the smoke test gives the child a client library.

The tree is a browser-shaped one on purpose: an application node named
"firefox", one ACTIVE frame (so the frame rule has something to enforce), a
tool bar with the chrome, and a destructive name to be refused.
"""

STATE_ACTIVE = 1
STATE_FOCUSED = 2
STATE_SHOWING = 4
STATE_VISIBLE = 8

_BY_CONST = {STATE_ACTIVE: "active", STATE_FOCUSED: "focused",
             STATE_SHOWING: "showing", STATE_VISIBLE: "visible"}
#: PyAtspiBackend.rect_ok passes this to getExtents
DESKTOP_COORDS = 0

#: every doAction that reached this module, as (element name, action index)
DO_ACTION_LOG: list[tuple[str, int]] = []

#: every selectChild that reached this module, as (element name, child index)
SELECT_LOG: list[tuple[str, int]] = []


class _StateSet:
    def __init__(self, names):
        self._names = set(names)

    def contains(self, const):
        return _BY_CONST.get(const) in self._names


class _Action:
    """The queryAction() interface of one node."""

    def __init__(self, node):
        self._node = node
        self.nActions = len(node.actions)

    def getName(self, i):
        return self._node.actions[i]

    def doAction(self, i):
        self._node.fired.append(i)
        DO_ACTION_LOG.append((self._node.name, i))
        return True


class _Selection:
    """The querySelection() interface of one node, real member names
    (VS-67): the tab-structure gate reads nSelectedChildren and
    getSelectedChild(i), and the answer is the selected CHILD node —
    never an index or a state (measured 2026-11-30 on the wayland guest's
    Dolphin strip)."""

    def __init__(self, node):
        self._node = node

    @property
    def nSelectedChildren(self):
        return len(self._node.selected)

    def getSelectedChild(self, i):
        return self._node.selected[i]

    def getSelectedChildren(self):
        return list(self._node.selected)

    def selectChild(self, i):
        kid = self._node.children[i]
        SELECT_LOG.append((kid.name, i))
        if kid not in self._node.selected:
            self._node.selected.append(kid)
        return True

    def clearSelection(self):
        self._node.selected.clear()
        return True


class Accessible:
    """The bit of pyatspi's Accessible that a walk reads."""

    def __init__(self, name="", role="", actions=(), states=(), children=(),
                 selected=None):
        self.name = name
        self.role = role
        self.actions = list(actions)
        self.states = list(states)
        self.children = list(children)
        #: real member on both clients (gi `get_parent`, inherited by the
        #: gi-based pyatspi Accessible): the tree answers through it
        self.parent = None
        for child in self.children:
            child.parent = self
        #: the Selection interface's content, or None for "this node has
        #: no Selection interface" (querySelection then raises, as it
        #: does on the bus)
        self.selected = None if selected is None else list(selected)
        self.fired: list[int] = []

    @property
    def childCount(self):
        return len(self.children)

    def getChildAtIndex(self, i):
        return self.children[i]

    def get_parent(self):
        return self.parent

    def getRoleName(self):
        return self.role

    def getAttributes(self):
        return ["toolkit:fake"]

    def queryAction(self):
        return _Action(self)

    def querySelection(self):
        # The real surface raises NotImplementedError when the node has no
        # Selection interface — the fake says so the same way, so the
        # backend's axis-off leg runs here exactly as it does on the bus.
        if self.selected is None:
            raise NotImplementedError("no selection interface")
        return _Selection(self)

    def get_state_set(self):
        # The real name (and the only one): the gi-based pyatspi 2.58.2 that
        # Fedora ships aliases `getState` to it and has no `getStates` at all
        # (bench/ATSPI-STATES.md) — the fake exposes exactly that surface, so
        # a client that reaches for the phantom name fails here as it does on
        # the host, instead of being comforted by a fake that invented it.
        return _StateSet(self.states)

    getState = get_state_set          # pyatspi's legacy alias


HOME = Accessible("Home", "push button", ("Press",))
TAB = Accessible("Page One", "page tab", ("Press",))
DANGER = Accessible("Delete profile", "push button", ("Press",))
BAR = Accessible("", "tool bar", children=[HOME, TAB])
FRAME = Accessible("Fake — Mozilla Firefox", "frame",
                   states=("active", "showing", "visible"),
                   children=[BAR, DANGER])
APP = Accessible("firefox", "application", children=[FRAME])
DESKTOP = Accessible("", "desktop", children=[APP])

# The file view (VS-25 increment 1): a named row with NO Action interface,
# inside a list that exposes Selection with nothing selected yet — the shape
# measured 2026-11-30 on the wayland guest's 500-row Dolphin list. It hangs
# on its own desktop, off DESKTOP, so a test that swaps Registry.getDesktop
# for the duration of one check never moves the firefox tree every other
# check pins.
ROW_PHOTO = Accessible("photo.jpg", "list item")
ROW_NOTES = Accessible("notes.txt", "list item")
ROW_OPEN = Accessible("open.svg", "list item")
FILE_VIEW = Accessible("", "layered pane",
                       children=[ROW_PHOTO, ROW_NOTES, ROW_OPEN],
                       selected=[])
DOLPHIN_FRAME = Accessible("Home — Dolphin", "frame",
                           states=("active", "showing", "visible"),
                           children=[FILE_VIEW])
DOLPHIN_APP = Accessible("dolphin", "application", children=[DOLPHIN_FRAME])
DOLPHIN_DESKTOP = Accessible("", "desktop", children=[DOLPHIN_APP])


class _Registry:
    @staticmethod
    def getDesktop(index=0):
        return DESKTOP


Registry = _Registry()
