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


class Accessible:
    """The bit of pyatspi's Accessible that a walk reads."""

    def __init__(self, name="", role="", actions=(), states=(), children=()):
        self.name = name
        self.role = role
        self.actions = list(actions)
        self.states = list(states)
        self.children = list(children)
        self.fired: list[int] = []

    @property
    def childCount(self):
        return len(self.children)

    def getChildAtIndex(self, i):
        return self.children[i]

    def getRoleName(self):
        return self.role

    def getAttributes(self):
        return ["toolkit:fake"]

    def queryAction(self):
        return _Action(self)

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


class _Registry:
    @staticmethod
    def getDesktop(index=0):
        return DESKTOP


Registry = _Registry()
