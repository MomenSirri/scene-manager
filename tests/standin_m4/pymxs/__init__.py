"""Minimal pymxs stand-in for testing Scene Manager logic outside 3ds Max (not shipped)."""
import contextlib
import re


class Name(str):
    pass


class MaxClass:
    def __init__(self, name, superclass="", defaults=None):
        self.name, self.superclass, self.defaults = name, superclass, dict(defaults or {})

    def __call__(self, **kw):
        o = MaxObj(self, dict(self.defaults))
        o.__dict__["_props"].update(kw)
        return o

    def __str__(self):
        return self.name

    __repr__ = __str__

    def __eq__(self, o):
        return isinstance(o, MaxClass) and o.name == self.name

    def __hash__(self):
        return hash(self.name)


class MaxObj:
    def __init__(self, cls, props):
        self.__dict__["_cls"] = cls
        self.__dict__["_props"] = props

    def __getattr__(self, k):
        p = self.__dict__["_props"]
        for key in p:
            if key.lower() == k.lower():
                return p[key]
        raise AttributeError(k)

    def __setattr__(self, k, v):
        p = self.__dict__["_props"]
        for key in p:
            if key.lower() == k.lower():
                p[key] = v
                return
        p[k] = v


class Color:
    def __init__(self, r, g, b, a=255.0):
        self.r, self.g, self.b, self.a = r, g, b, a

    def __eq__(self, o):
        return isinstance(o, Color) and (self.r, self.g, self.b, self.a) == (o.r, o.g, o.b, o.a)


class Point3:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


COLOR_CLS, POINT3_CLS, NAME_CLS = MaxClass("Color"), MaxClass("Point3"), MaxClass("Name")


class Node(MaxObj):
    _next = [1]

    def __init__(self, cls, name, props):
        super().__init__(cls, dict(props, name=name))
        h = Node._next[0]
        Node._next[0] += 1
        self.__dict__["inode"] = type("I", (), {"handle": h})()


class ElementMgr:
    def __init__(self):
        self.els, self.active, self.files = [], True, {}

    def NumRenderElements(self):
        return len(self.els)

    def GetRenderElement(self, i):
        return self.els[i]

    def SetRenderElementFilename(self, i, p):
        self.files[i] = p

    def GetRenderElementFilename(self, i):
        return self.files.get(i, "")

    def GetElementsActive(self):
        return self.active

    def SetElementsActive(self, b):
        self.active = b


class LayerMgr:
    def __init__(self):
        self.json = '{"layers":[]}'

    def saveLayersToJSON(self):
        return self.json

    def loadLayersFromJSON(self, s):
        self.json = s
        return True


class Presets:
    """As in Max 2026: LoadCategories returns a BitArray of indices (here a set), MapIndexToCategory the
    name; loading a preset rebuilds the render elements and empties light-select lists (#(undefined, ...))."""
    CATS = {1: "Common", 2: "Email Notifications", 3: "Scripts", 4: "Assign Renderer", 32: "V-Ray"}

    def __init__(self, rt=None):
        self.loaded = []
        self.rt = rt
        self.values = {}   # renderer props a test preset sets on load

    def _set_values(self):
        for k, v in self.values.items():
            setattr(self.rt.renderers.current, k, v)

    def _wipe_light_selects(self):
        if self.rt is None:
            return
        mgr = self.rt._elmgr
        new = []
        for el in mgr.els:
            props = dict(el._props)
            if "lightselect" in el._cls.name.lower() and "lights" in props:
                props["lights"] = [None] * len(props["lights"] or [])
            new.append(MaxObj(el._cls, props))
        mgr.els = new

    def LoadAll(self, i, f):
        self.loaded.append(("all", f))
        self._set_values()
        self._wipe_light_selects()

    def LoadCategories(self, f):
        return set(self.CATS)

    def MapIndexToCategory(self, f, i):
        return self.CATS.get(i)

    def Load(self, i, f, bits, loadNodes=None):
        self.loaded.append(("some", f, bits))
        self._set_values()
        self._wipe_light_selects()

    def SaveAll(self, i, f):
        open(f, "w").write("rps")


class _NS:
    pass


class _Dummy:
    """Permissive value for runtime names other modules use (stand-in only)."""
    def __getattr__(self, k): return _Dummy()
    def __call__(self, *a, **k): return _Dummy()
    def __bool__(self): return False
    def __iter__(self): return iter(())
    def __len__(self): return 0
    def __int__(self): return 0
    def __float__(self): return 0.0
    def __str__(self): return ""
    def __getitem__(self, i): raise IndexError(i)


class Runtime:
    def __getattr__(self, k):
        if k.startswith("_"):
            raise AttributeError(k)
        return _Dummy()

    def __init__(self):
        self.reset()

    def reset(self):
        self.Name, self.Color, self.Point3 = Name, Color, Point3
        self.V_Ray_7 = MaxClass("V_Ray_7", "RendererClass", {
            "imageSampler_type_new": 1, "twoLevel_threshold": 0.01, "twoLevel_baseSubdivs": 1,
            "twoLevel_fineSubdivs": 24, "progressive_noise_threshold": 0.005, "progressive_max_render_time": 1.0,
            "gi_on": True, "gi_primary_type": 2, "gi_secondary_type": 3, "lightcache_subdivs": 1000,
            "options_displacement": True, "options_maxDepth_on": False, "options_maxDepth": 5,
            "output_splitgbuffer": False, "output_splitfilename": "", "output_saveRawFile": False,
            "output_on": True, "output_splitbitmap": None, "output_separateFolders": False,
            "output_rawFileName": "", "colorMapping_type": 6, "system_region_x": 64,
            "environment_gi_on": False, "filter_kernel": None, "colorMapping_darkMult": 1.0})
        self.CoronaRenderer = MaxClass("CoronaRenderer", "RendererClass", {
            "adaptivity_targetError": 2.0, "progressive_passLimit": 0, "progressive_timeLimit": 0,
            "denoise_filterType": 0, "denoise_blendAmount": 0.65, "gi_primarySolver": 0, "gi_secondarySolver": 3,
            "shading_maxRayDepth": 25, "shading_maxSampleIntensity": 20.0, "lights_samplesMult": 2.0,
            "colorMap_simpleExposure": 0.0, "colorMap_highlightCompression": 1.0, "bloomGlare_enabled": False})
        self.Arnold = MaxClass("Arnold", "RendererClass", {"AA_samples": 3, "GI_diffuse_samples": 2})
        self.Default_Scanline_Renderer = MaxClass("Default_Scanline_Renderer", "RendererClass", {"antiAliasing": True})
        self.RendererClass = _NS()
        self.RendererClass.classes = [self.Default_Scanline_Renderer, self.V_Ray_7, self.CoronaRenderer, self.Arnold]
        self.renderers = _NS()
        self.renderers.current = self.V_Ray_7()
        self._elmgr = ElementMgr()
        self.maxOps = _NS()
        self.maxOps.GetCurRenderElementMgr = lambda: self._elmgr
        self.maxOps.getNodeByHandle = lambda h: next((n for n in self._nodes if n.inode.handle == h), None)
        self._layers = LayerMgr()
        self.renderPresets = Presets(self)
        self._nodes = []
        self.lights = []
        self.cameras = []
        self.selection = []
        self.environmentMap = None
        self.renderWidth, self.renderHeight, self.renderPixelAspect = 1920, 1080, 1.0
        self.rendSaveFile, self.rendOutputFilename = False, ""
        self.maxFileName, self.maxFilePath = "Street.max", "C:/proj/"
        self.pathConfig = _NS()
        self.pathConfig.getCurrentProjectFolder = lambda: "C:/proj"
        self.renderSceneDialog = _NS()
        self.renderSceneDialog.isOpen = lambda: False
        self.renderSceneDialog.close = lambda: None
        self.renderSceneDialog.open = lambda: None
        self.rootNode = MaxObj(MaxClass("RootNode"), {})
        self.custAttributes = _NS()
        self.custAttributes.add = lambda n, ca: n.__setattr__("sm_json", "")
        self.SM_SceneManagerDataCA = None
        self._save_required = False
        self.viewport = _NS()
        self._cam = None
        self.viewport.getCamera = lambda: self._cam
        self.viewport.setCamera = lambda c: setattr(self, "_cam", c)
        self.rendTimeType, self.rendNThFrame, self.rendPickupFrames = 1, 1, ""
        self.anim_range, self.mxs_globals, self.quiet = (0, 100), {}, False
        self.rendered = []  # one entry per "max quick render": the files it wrote
        self.LayerManager = _NS()
        self.LayerManager.count = 0

    # ---- scene helpers for tests ----
    def add_light(self, name, cls_name="VRayLight", **props):
        cls = MaxClass(cls_name, "light")
        n = Node(cls, name, dict({"on": True, "multiplier": 10.0}, **props))
        self._nodes.append(n)
        self.lights.append(n)
        return n

    def add_element(self, cls_name, name, **props):
        el = MaxObj(MaxClass(cls_name, "RenderElement"), dict({"elementName": name, "enabled": True}, **props))
        self._elmgr.els.append(el)
        return el

    # ---- runtime functions ----
    def classOf(self, v):
        if isinstance(v, MaxObj):
            return v._cls
        if isinstance(v, Color):
            return COLOR_CLS
        if isinstance(v, Point3):
            return POINT3_CLS
        if isinstance(v, Name):
            return NAME_CLS
        return MaxClass(type(v).__name__)

    def superClassOf(self, v):
        return MaxClass(v._cls.superclass) if isinstance(v, MaxObj) else MaxClass("Value")

    def isProperty(self, obj, name):
        if obj is None:
            return False
        if isinstance(obj, MaxObj):
            return any(k.lower() == str(name).lower() for k in obj._props)
        return hasattr(obj, str(name))

    def getProperty(self, obj, name):
        return getattr(obj, str(name))

    def setProperty(self, obj, name, v):
        if not self.isProperty(obj, name):
            raise RuntimeError("no property %s" % name)
        setattr(obj, str(name), v)

    def getPropNames(self, obj):
        return [Name(k) for k in obj._props if k != "name"]

    def isValidNode(self, n):
        return isinstance(n, Node)

    def SM_presetCategories(self, f, skip):
        out = {i for i in self.renderPresets.LoadCategories(f)
               if (self.renderPresets.MapIndexToCategory(f, i) or "").lower() != skip}
        return out or None

    def SM_presetCategoryNames(self, f):
        return [(i, self.renderPresets.MapIndexToCategory(f, i)) for i in sorted(self.renderPresets.LoadCategories(f))]

    def getNodeByName(self, n):
        return next((x for x in self._nodes if x.name == n), None)

    def execute(self, s):
        s = s.strip()
        if s == "(vfbControl #getLayerMgr)[1]":
            return self._layers
        m = re.match(r"#\{([\d,]*)\}$", s)
        if m:
            return {int(x) for x in m.group(1).split(",") if x}
        if "SM_SceneManagerDataCA" in s:
            return None
        m = re.match(r"\(\((\w+)\) as integer\) / TicksPerFrame", s)
        if m:
            return 0
        if s.startswith("sliderTime ="):
            return None
        if s.startswith("persistent global"):
            return None
        m = re.match(r"if classOf (\w+) == Point2", s)
        if m:
            v = self.mxs_globals.get(m.group(1))
            return None if v is None else list(v)
        if s.startswith("#((animationRange.start"):
            return list(self.anim_range)
        m = re.match(r"animationRange = interval (-?\d+)f (-?\d+)f", s)
        if m:
            self.anim_range = (int(m.group(1)), int(m.group(2)))
            return None
        m = re.match(r"SM_timelineUser = \[(-?\d+),(-?\d+)\]; SM_timelineSet = \[(-?\d+),(-?\d+)\]", s)
        if m:
            g = [int(x) for x in m.groups()]
            self.mxs_globals.update(SM_timelineUser=(g[0], g[1]), SM_timelineSet=(g[2], g[3]))
            return None
        if s == "max quick render":
            return self._quick_render()
        if "RegisterNotification SM_batchDialogCB" in s:
            self.mxs_globals["watch"] = True
            return None
        if "UnRegisterNotification id:#sm_batch" in s:
            self.mxs_globals["watch"] = False
            return None
        if s == "SM_batchDialogs = #()":
            self.mxs_globals["dialogs"] = []
            return None
        if s == "SM_batchDialogs":
            return list(self.mxs_globals.get("dialogs", []))
        return None  # other MAXScript: ignored by the stand-in

    def GetQuietMode(self):
        return self.quiet

    def SetQuietMode(self, b):
        self.quiet = bool(b)

    def _quick_render(self):
        """Writes every output file the way Max 2026 + V-Ray 7.40 did in the live probes (tests/live/io8tuc):
        - main output: name.ext (name0000.ext for a range); an existing one is Max's "File Exists" dialog,
          which quiet mode skips;
        - V-Ray frame buffer on (output_on): Max element file names are ignored; elements are written only as
          V-Ray channels <split>.<element>.0000.ext (+ RGB_color, Alpha), per-channel sub folders with
          output_separateFolders, and only once output_splitbitmap holds a saved bitmap;
          frame buffer off: Max writes each element to its own file name, no channels;
        - raw: <raw>.0000.ext, only with the frame buffer on;
        - an existing V-Ray file is V-Ray's "File Exists" dialog, shown even in quiet mode. Here an unanswered
          dialog raises; with the batch's dialog watcher registered it is answered Overwrite and logged."""
        import os
        r = self.renderers.current
        vray = str(r._cls).startswith("V_Ray")
        vfb = vray and getattr(r, "output_on", True)
        main, files = [], []
        if self.rendSaveFile and self.rendOutputFilename:
            main.append(self.rendOutputFilename)
        els = [(el, self._elmgr.files.get(i)) for i, el in enumerate(self._elmgr.els) if el.enabled] \
            if self._elmgr.active else []
        if not vfb:
            main += [f for _, f in els if f]
        if vfb and getattr(r, "output_saveRawFile", False) and getattr(r, "output_rawFileName", ""):
            root, ext = os.path.splitext(r.output_rawFileName)
            files.append(root + ".0000" + ext)
        if vfb and r.output_splitgbuffer and r.output_splitfilename and r.output_splitbitmap is not None:
            root, ext = os.path.splitext(r.output_splitfilename)
            for ch in ["RGB_color", "Alpha"] + [str(el.elementName) for el, _ in els]:
                if r.output_separateFolders:
                    files.append(os.path.join(os.path.dirname(root), ch, "%s.%s.0000%s" % (os.path.basename(root), ch, ext)))
                else:
                    files.append("%s.%s.0000%s" % (root, ch, ext))
        for f in main:
            if os.path.exists(f) and not self.quiet:
                raise RuntimeError("File Exists dialog: " + f)
        for f in files:
            if os.path.exists(f):
                if not self.mxs_globals.get("watch"):
                    raise RuntimeError("V-Ray File Exists dialog: " + f)
                self.mxs_globals.setdefault("dialogs", []).append("File Exists -> overwrite")
        for f in main + files:
            os.makedirs(os.path.dirname(f) or ".", exist_ok=True)
            open(f, "w").write("img")
        self.rendered.append(main + files)
        return True

    def Bitmap(self, w, h, fileName=""):
        return MaxObj(MaxClass("Bitmap"), {"width": w, "height": h, "filename": fileName})

    def save(self, bm):
        import os
        os.makedirs(os.path.dirname(bm.filename) or ".", exist_ok=True)
        open(bm.filename, "w").write("bm")

    def close(self, bm):
        pass

    def setSaveRequired(self, b):
        self._save_required = b

    def redrawViews(self):
        pass


runtime = Runtime()


@contextlib.contextmanager
def undo(on, label=""):
    yield
