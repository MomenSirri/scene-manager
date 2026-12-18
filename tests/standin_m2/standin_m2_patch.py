"""Extra pymxs stand-in calls for tests/test_data_safety.py (data helper, merge, xref). Not a Max emulator."""
import re
import types

from pymxs import Node, XRef, runtime as _rt

_DATA_CA, _BACKUP_CA = object(), object()


def patch(rt):
    cls = type(rt)
    rt.SM_SceneManagerDataCA = _DATA_CA
    rt.SM_SceneManagerBackupCA = _BACKUP_CA
    rt.fake_files = {}

    def add(node, ca):
        if ca is _BACKUP_CA:
            node.sm_backups = ""
        else:
            node.sm_json = ""
    cls.custAttributes = property(lambda self: types.SimpleNamespace(add=add))

    base_execute = cls.execute if not hasattr(cls, "_orig_execute") else cls._orig_execute
    cls._orig_execute = base_execute

    def execute(self, code):
        m = re.match(r'for o in helpers where matchPattern o.name pattern:"(.*)\*" collect o', code)
        if m:
            return [n for n in self.nodes if n._cls.sup == "helper" and n.name.lower().startswith(m.group(1).lower())]
        return base_execute(self, code)
    cls.execute = execute

    def Point(self, name="Point", **kw):
        n = Node(name, "Point", "helper")
        self.nodes.append(n)
        return n
    cls.Point = Point
    cls.getHandleByAnim = lambda self, n: n.inode.handle
    cls.Array = lambda self, *a: list(a)

    def fake_node(self, name, raw):
        n = Node(name, "Point", "helper")
        n.sm_json = raw
        self.nodes.append(n)
        return n
    cls.fake_node = fake_node

    def getMAXFileObjectNames(self, path, quiet=False):
        return list(self.fake_files.get(path, {}))
    cls.getMAXFileObjectNames = getMAXFileObjectNames

    def mergeMAXFile(self, path, names, *flags, quiet=False):
        for nm in names:
            raw = self.fake_files[path][nm]
            if raw is None:
                self.nodes.append(Node(nm, "Box", "GeometryClass"))
            else:
                self.fake_node(nm, raw)
        return True
    cls.mergeMAXFile = mergeMAXFile

    def fake_xref(self, filename, raw):
        x = XRef(filename)
        child = Node("SceneManager_Data_x", "Point", "helper")
        child.sm_json = raw
        child.children = []
        x.tree = types.SimpleNamespace(children=[child])
        self.xrefs.files.append(x)
        return x
    cls.fake_xref = fake_xref
