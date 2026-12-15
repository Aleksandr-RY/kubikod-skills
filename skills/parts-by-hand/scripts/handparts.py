# handparts.py - детали "руками" в Blender 5.2 (только в фоне): оболочка по телу, тело вращения, полосы по кругу,
# рельеф по картинке, материалы с запеканием в текстуры, клинок и пластины, мелочи перед сдачей.
#
# Из командной строки - по описанию шагов в JSON (см. SKILL.md, "Запуск по JSON"):
#     blender -b --factory-startup --python-exit-code 2 -P handparts.py -- steps.json
#
# Оси как в fitlib комплекта: Z вверх, персонаж смотрит в -Y, его ПРАВАЯ сторона = -X, подошвы на z = 0, всё в метрах.
# Экспорт glTF сам переводит в Y вверх / лицо в +Z (договор).
import bpy, bmesh, math, os, sys, json, time
import numpy as np
from mathutils import Vector, Matrix, kdtree
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
_COMMON = os.path.normpath(os.path.join(HERE, '..', '..', 'character-assembly', 'scripts'))
for _p in (HERE, _COMMON):
    if _p not in sys.path: sys.path.insert(0, _p)
import fitlib as F          # V, setV, tree, signed, really_inside, surface_points ... (character-assembly)

LOG = []


def say(*a):
    s = ' '.join(str(x) for x in a); print('HP', s); LOG.append(s)


# =============================================================== 0. objects, small things
def clear_scene():
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.textures, bpy.data.cameras, bpy.data.lights):
        for x in list(coll):
            if x.users == 0: coll.remove(x)


def link(ob):
    bpy.context.scene.collection.objects.link(ob); return ob


def activate(ob, *more):
    for o in bpy.context.view_layer.objects:
        if o is not None: o.select_set(False)          # после удаления объектов слой может отдать None
    for o in (ob,) + more: o.select_set(True)
    bpy.context.view_layer.objects.active = ob


def obj_from_bm(bm, name):
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free(); ob = bpy.data.objects.new(name, me); return link(ob)


def copy_obj(ob, name):
    """независимая копия меша без модификаторов и родителя, в том же месте"""
    mw = ob.matrix_world.copy(); c = ob.copy(); c.data = ob.data.copy(); c.name = name; c.data.name = name
    link(c); c.parent = None; c.matrix_world = mw
    for m in list(c.modifiers): c.modifiers.remove(m)
    return c


def apply_mod(ob, m):
    activate(ob); bpy.ops.object.modifier_apply(modifier=m.name)


def apply_transform(ob):
    activate(ob); bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)


def tris(ob):
    return sum(len(p.vertices) - 2 for p in ob.data.polygons)


def weld(ob, dist=0.0004):
    bm = bmesh.new(); bm.from_mesh(ob.data); bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=dist)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=dist * 0.25); bm.to_mesh(ob.data); bm.free(); ob.data.update()


def join(objs, name):
    """несколько объектов -> один меш `name` (парные детали в один mod_<слот>)"""
    activate(objs[0], *objs[1:]); bpy.ops.object.join(); ob = bpy.context.view_layer.objects.active; ob.name = name; ob.data.name = name; return ob


def mirror_x(ob, name):
    return F.mirror_x(ob, name)


def load_body(path, name='body'):
    """GLB тела без скелета -> один меш с применёнными трансформациями"""
    return F.load_glb(path, name)


def load_rigged(path):
    """GLB со скелетом (как даёт rig.py): (rig, {имя: меш}); ничего не применяется и не соединяется"""
    before = set(bpy.data.objects); bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    rig = next((o for o in new if o.type == 'ARMATURE'), None)
    return rig, {o.name: o for o in new if o.type == 'MESH'}


def _edges(ob):
    ev = np.empty(len(ob.data.edges) * 2, np.int32); ob.data.edges.foreach_get('vertices', ev); return ev.reshape(-1, 2)


def _delete_verts(ob, mask):
    bm = bmesh.new(); bm.from_mesh(ob.data); bm.verts.ensure_lookup_table()
    dead = [bm.verts[i] for i in np.where(mask)[0]]
    if dead: bmesh.ops.delete(bm, geom=dead, context='VERTS')
    bm.to_mesh(ob.data); bm.free(); ob.data.update()


def keep_big(ob, min_share=0.05, min_faces=12):
    """убирает мелкие оторванные кусочки (островки меньше min_share от самого большого)"""
    bm = bmesh.new(); bm.from_mesh(ob.data); bm.faces.ensure_lookup_table(); seen = set(); isl = []
    for f in bm.faces:
        if f.index in seen: continue
        cur = [f]; seen.add(f.index); i = 0
        while i < len(cur):
            for e in cur[i].edges:
                for g in e.link_faces:
                    if g.index not in seen: seen.add(g.index); cur.append(g)
            i += 1
        isl.append(cur)
    if not isl: bm.free(); return 0
    big = max(len(c) for c in isl); kill = [f for c in isl if len(c) < max(min_faces, min_share * big) for f in c]
    if kill:
        bmesh.ops.delete(bm, geom=kill, context='FACES')
        loose = [v for v in bm.verts if not v.link_faces]
        if loose: bmesh.ops.delete(bm, geom=loose, context='VERTS')
    bm.to_mesh(ob.data); bm.free(); ob.data.update(); return len(kill)


def fill_small_holes(ob, max_edges=40):
    """заделать мелкие дырки (до max_edges рёбер по краю): на сетке генерата их десятки, и потом у каждой вырастает валик
    края - броня покрывается "оспинами" (проверено на кирасе). Большие проёмы (шея, пройма, низ) не трогаются."""
    bm = bmesh.new(); bm.from_mesh(ob.data); n0 = len(bm.faces)
    res = bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=max_edges)
    new = res.get('faces', [])
    if new: bmesh.ops.triangulate(bm, faces=new)
    k = len(new); bm.to_mesh(ob.data); bm.free(); ob.data.update(); return k


def recalc_normals(ob):
    bm = bmesh.new(); bm.from_mesh(ob.data); bmesh.ops.recalc_face_normals(bm, faces=bm.faces); bm.to_mesh(ob.data); bm.free(); ob.data.update()


def orient(ob, outward_from):
    """открытая поверхность: все грани смотрят ОТ точки outward_from (центр шлема, ось руки...). recalc на открытой сетке может
    вывернуть всё внутрь - тогда толщина уйдёт не в ту сторону."""
    recalc_normals(ob); me = ob.data; c = np.array(outward_from, float)
    cen = np.array([p.center for p in me.polygons]); nr = np.array([p.normal for p in me.polygons]); ar = np.array([p.area for p in me.polygons])
    if ((((cen - c) * nr).sum(1)) * ar).sum() < 0:
        bm = bmesh.new(); bm.from_mesh(me); bmesh.ops.reverse_faces(bm, faces=bm.faces); bm.to_mesh(me); bm.free(); me.update()


def smooth_by_angle(ob, deg=35):
    me = ob.data
    try:
        me.shade_smooth(); me.set_sharp_from_angle(angle=math.radians(deg))
    except AttributeError:
        for p in me.polygons: p.use_smooth = True
        activate(ob); bpy.ops.object.shade_smooth_by_angle(angle=math.radians(deg))


def unwrap(ob, margin=0.004, angle=66):
    """собственная развёртка детали в слой UVMap (единственный, его берёт экспорт)"""
    me = ob.data
    for l in list(me.uv_layers):
        if l.name != 'UVMap': me.uv_layers.remove(l)
    if not me.uv_layers: me.uv_layers.new(name='UVMap')
    me.uv_layers.active = me.uv_layers['UVMap']; me.uv_layers['UVMap'].active_render = True
    activate(ob); bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(angle_limit=math.radians(angle), island_margin=margin, area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode='OBJECT')


def drop_extra_uvs(ob, keep='UVMap'):
    for l in list(ob.data.uv_layers):
        if l.name != keep: ob.data.uv_layers.remove(l)


# =============================================================== 1. fields: "где деталь есть" (+ есть, - нет, граница = 0, в метрах)
def f_height(z0=-1e9, z1=1e9):
    return lambda co: np.minimum(co[:, 2] - z0, z1 - co[:, 2])


def f_plane(point, normal):
    """+ с той стороны, куда смотрит normal"""
    p = np.array(point, float); n = np.array(normal, float); n /= np.linalg.norm(n)
    return lambda co: (co - p) @ n


def f_sphere(center, r, inside=True):
    c = np.array(center, float); s = 1.0 if inside else -1.0
    return lambda co: s * (r - np.linalg.norm(co - c, axis=1))


def f_ellipsoid(center, radii, inside=True):
    c = np.array(center, float); R = np.array(radii, float); s = 1.0 if inside else -1.0
    return lambda co: s * (1.0 - np.linalg.norm((co - c) / R, axis=1)) * float(R.min())


def f_and(*fs):
    return lambda co: np.min([f(co) for f in fs], axis=0)


def f_or(*fs):
    return lambda co: np.max([f(co) for f in fs], axis=0)


def f_not(f):
    return lambda co: -f(co)


_PL = {'xz': (0, 2), 'yz': (1, 2), 'xy': (0, 1)}


def _poly_sd(P, poly):
    """знаковое расстояние до многоугольника на плоскости (+ внутри)"""
    poly = np.asarray(poly, float); d = np.full(len(P), np.inf); ins = np.zeros(len(P), bool); m = len(poly)
    for i in range(m):
        a = poly[i]; b = poly[(i + 1) % m]; ab = b - a; ap = P - a
        t = np.clip((ap @ ab) / max(ab @ ab, 1e-18), 0, 1); d = np.minimum(d, np.linalg.norm(P - (a + t[:, None] * ab), axis=1))
        ins ^= ((a[1] > P[:, 1]) != (b[1] > P[:, 1])) & (P[:, 0] < (b[0] - a[0]) * (P[:, 1] - a[1]) / (b[1] - a[1] + 1e-30) + a[0])
    return np.where(ins, d, -d)


def f_poly(points, plane='xz', inside=True):
    """контур на плоскости проекции: 'xz' - вид спереди (точки (x, z)), 'yz' - вид сбоку, 'xy' - сверху"""
    i, j = _PL[plane]; s = 1.0 if inside else -1.0
    return lambda co: s * _poly_sd(co[:, [i, j]], points)


def f_side(side='front', at=0.0):
    """+ на своей стороне: front (y < at), back (y > at), right (x < at), left (x > at), up (z > at), down (z < at)"""
    k, s = {'front': (1, -1), 'back': (1, 1), 'right': (0, -1), 'left': (0, 1), 'up': (2, 1), 'down': (2, -1)}[side]
    return lambda co: s * (co[:, k] - at)


def f_hole(points, plane='xz', side='front', at=0.0):
    """вырез (глазница, прорезь): убрать то, что внутри контура И на стороне side; задняя стенка не задевается"""
    return f_or(f_poly(points, plane, inside=False), f_not(f_side(side, at)))


def ellipse(cx, cz, rx, rz, n=40, rot=0.0):
    t = np.linspace(0, 2 * np.pi, n, endpoint=False); c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    x, z = rx * np.cos(t), rz * np.sin(t); return np.c_[cx + c * x - s * z, cz + s * x + c * z]


def round_poly(points, rounds=3):
    """скругляет углы многоугольника (срезание углов Чайкина): из 5-6 точек - плавная глазница"""
    P = np.asarray(points, float)
    for _ in range(rounds):
        Q = np.roll(P, -1, 0); P = np.concatenate([0.75 * P + 0.25 * Q, 0.25 * P + 0.75 * Q], 1).reshape(-1, 2)
    return P


def _load_gray(path):
    img = bpy.data.images.load(path, check_existing=False); w, h = img.size
    px = np.empty(w * h * 4, np.float32); img.pixels.foreach_get(px); bpy.data.images.remove(img)
    return px.reshape(h, w, 4)[..., :3].mean(-1)            # строка 0 = НИЗ картинки


def _blur(a, r):
    for _ in range(int(r)):
        for ax in (0, 1):
            q = np.pad(a, [(1, 1) if i == ax else (0, 0) for i in (0, 1)], mode='edge')
            a = (np.take(q, range(0, a.shape[ax]), axis=ax) + np.take(q, range(1, a.shape[ax] + 1), axis=ax) + np.take(q, range(2, a.shape[ax] + 2), axis=ax)) / 3
    return a


def _sample(g, u, v):
    h, w = g.shape; x = np.clip(u * w - 0.5, 0, w - 1.001); y = np.clip(v * h - 0.5, 0, h - 1.001); i, j = x.astype(int), y.astype(int); tx, ty = x - i, y - j
    out = g[j, i] * (1 - tx) * (1 - ty) + g[j, i + 1] * tx * (1 - ty) + g[j + 1, i] * (1 - tx) * ty + g[j + 1, i + 1] * tx * ty
    return np.where((u < 0) | (u > 1) | (v < 0) | (v > 1), 0.0, out)


def f_mask(image, rect, back=None, split_y=None, blur=2):
    """маска-картинка вида спереди: белое = деталь есть. rect = (x0, z0, x1, z1) - какие метры мира покрывает картинка
    (берётся из ortho_shot). back - своя маска вида сзади (тогда split_y: точки с y > split_y берут её)."""
    g = _blur(_load_gray(image), blur); x0, z0, x1, z1 = rect; wm = (x1 - x0) / g.shape[1] * max(blur, 1) * 2
    gb = _blur(_load_gray(back), blur) if back else None

    def f(co):
        u = (co[:, 0] - x0) / (x1 - x0); v = (co[:, 2] - z0) / (z1 - z0); val = _sample(g, u, v)
        if gb is not None:
            bk = co[:, 1] > split_y; val[bk] = _sample(gb, 1 - u[bk], v[bk])
        return (val - 0.5) * wm
    return f


def f_bones(body, groups, level=0.5, k=4):
    """по весам костей тела со скелетом: + там, где сумма весов групп groups больше level"""
    co = F.V(body); idx = {body.vertex_groups[g].index for g in groups if g in body.vertex_groups}
    if not idx: raise RuntimeError('no such vertex groups on the body: %s' % groups)
    w = np.zeros(len(co))
    for v in body.data.vertices:
        for g in v.groups:
            if g.group in idx: w[v.index] += g.weight
    kd = kdtree.KDTree(len(co))
    for i, p in enumerate(co): kd.insert(p, i)
    kd.balance()

    def f(P):
        out = np.empty(len(P))
        for i, q in enumerate(P): out[i] = np.mean([w[j] for _, j, _ in kd.find_n(q, k)])
        return (out - level) * 0.05
    return f


def _seg_dist(P, a, b, r=0.0):
    a = np.asarray(a, float); ab = np.asarray(b, float) - a; t = np.clip(((P - a) @ ab) / max(ab @ ab, 1e-12), 0, 1)
    return np.linalg.norm(P - (a + t[:, None] * ab), axis=1) - r


def f_nearest(segments, keep):
    """по ближайшей кости: + там, где ближайшая "колбаса" из segments - одна из keep. segments = {имя: (a, b[, радиус])} из
    segments_from_marks(...) (тело без скелета; радиусы есть) или segments_from_rig(rig). Радиус важен: без него грудь
    ближе к оси плеча, чем к оси торса, и кираса теряла грудь (проверено)."""
    keep = [k for k in keep]; other = [k for k in segments if k not in keep]

    def f(P):
        dk = np.min([_seg_dist(P, *segments[k]) for k in keep], axis=0)
        do = np.min([_seg_dist(P, *segments[k]) for k in other], axis=0) if other else np.full(len(P), 9.0)
        return do - dk
    return f


def marks(body, headless=True):
    """суставы тела в A-позе (bodymarks комплекта); печатает PROBLEM, если поза не годится"""
    import bodymarks
    m, bad = bodymarks.body_marks(body, headless=headless)
    for b in bad: say('PROBLEM', b)
    return m


def segments_from_marks(m):
    """оси частей тела с примерными радиусами (от роста): torso, upperarm_L/R, forearm_, hand_, thigh_, shin_, foot_"""
    H = m.get('full_height_est', m['height']); tw = 0.5 * (m['torso_edge'][1] - m['torso_edge'][0])
    s = {'torso': (m['pelvis'], m['neck_base'], tw)}
    for d in 'LR':
        s.update({f'upperarm_{d}': (m[f'shoulder_{d}'], m[f'elbow_{d}'], 0.026 * H), f'forearm_{d}': (m[f'elbow_{d}'], m[f'wrist_{d}'], 0.022 * H),
                  f'hand_{d}': (m[f'wrist_{d}'], m[f'fingertip_{d}'], 0.015 * H), f'thigh_{d}': (m[f'hip_{d}'], m[f'knee_{d}'], 0.042 * H),
                  f'shin_{d}': (m[f'knee_{d}'], m[f'ankle_{d}'], 0.03 * H), f'foot_{d}': (m[f'ankle_{d}'], m[f'toe_{d}'], 0.022 * H)})
    return s


def segments_from_rig(rig, radii=None):
    """оси костей скелета; radii = {имя кости: радиус} (по умолчанию торс 0,09, ноги 0,05, руки 0,035 м)"""
    mw = rig.matrix_world; out = {}
    for b in rig.data.bones:
        n = b.name; r = (radii or {}).get(n)
        if r is None: r = 0.09 if n.startswith(('Spine', 'Hips')) else 0.05 if 'Leg' in n else 0.035 if 'Arm' in n else 0.02
        out[n] = (np.array(mw @ b.head_local), np.array(mw @ b.tail_local), r)
    return out


# =============================================================== 2. cutting by a field: ровный край по любой границе
def cut(ob, field, weld_dist=0.0008):
    """режет поверхность по нулю поля: рёбра, через которые проходит граница, делятся точно в нуле, грани по ней
    разрезаются, всё с минусом удаляется. Край получается гладкий (а не лесенка из граней), даже на сетке генерата."""
    bm = bmesh.new(); bm.from_mesh(ob.data); bm.verts.ensure_lookup_table(); mw = np.array(ob.matrix_world)
    co = np.array([v.co[:] for v in bm.verts]); cow = co @ mw[:3, :3].T + mw[:3, 3]
    f = field(cow) if callable(field) else np.asarray(field, float)
    lay = bm.verts.layers.float.new('_hp_f'); eps = 1e-10
    for v, x in zip(bm.verts, f): v[lay] = float(x) if abs(x) > eps else 0.0
    for e in list(bm.edges):
        a, b = e.verts; fa, fb = a[lay], b[lay]
        if (fa > 0 and fb < 0) or (fa < 0 and fb > 0):
            t = fa / (fa - fb); p = a.co.lerp(b.co, t); ne, nv = bmesh.utils.edge_split(e, a, t); nv.co = p; nv[lay] = 0.0
    pairs = []
    for fc in bm.faces:
        z = [v for v in fc.verts if v[lay] == 0.0]
        if len(z) == 2 and bm.edges.get(z) is None and any(v[lay] > 0 for v in fc.verts) and any(v[lay] < 0 for v in fc.verts):
            pairs.append(z)
    for z in pairs:
        try: bmesh.ops.connect_verts(bm, verts=z)
        except Exception: pass
    dead = [fc for fc in bm.faces if any(v[lay] < 0 for v in fc.verts)]
    if dead: bmesh.ops.delete(bm, geom=dead, context='FACES')
    loose = [v for v in bm.verts if not v.link_faces]
    if loose: bmesh.ops.delete(bm, geom=loose, context='VERTS')
    if weld_dist: bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=weld_dist)
    bm.verts.layers.float.remove(lay); bm.to_mesh(ob.data); bm.free(); ob.data.update()


def boolean(ob, cutter, op='DIFFERENCE', keep_cutter=False):
    """булева операция (EXACT). Для отверстий в уже толстой детали; на тонкой поверхности лучше cut() до finish()."""
    m = ob.modifiers.new('bool', 'BOOLEAN'); m.object = cutter; m.operation = op; m.solver = 'EXACT'; apply_mod(ob, m)
    if not keep_cutter: bpy.data.objects.remove(cutter, do_unlink=True)


def prism(points, plane='xz', depth=(-1.0, 1.0), name='cutter'):
    """резак для boolean: контур на плоскости, вытянутый поперёк неё от depth[0] до depth[1]"""
    i, j = _PL[plane]; k = 3 - i - j; bm = bmesh.new(); vs = []
    for d in depth:
        ring = []
        for p in points:
            c = [0.0, 0.0, 0.0]; c[i], c[j], c[k] = p[0], p[1], d; ring.append(bm.verts.new(c))
        vs.append(ring)
    bm.faces.new(vs[0]); bm.faces.new(vs[1][::-1]); n = len(points)
    for a in range(n): bm.faces.new((vs[0][a], vs[0][(a + 1) % n], vs[1][(a + 1) % n], vs[1][a]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces); return obj_from_bm(bm, name)


# =============================================================== 3. finish: толщина, фаска, валик по краю, гладкость, развёртка
def raise_rim(ob, height=0.0015, width=0.01):
    """валик по краю (как завальцованная кромка доспеха): точки ближе width к открытому краю уходят наружу по нормали"""
    bm = bmesh.new(); bm.from_mesh(ob.data); bm.normal_update(); bnd = [v.co.copy() for v in bm.verts if v.is_boundary]
    if bnd:
        kd = kdtree.KDTree(len(bnd))
        for i, p in enumerate(bnd): kd.insert(p, i)
        kd.balance()
        for v in bm.verts:
            d = kd.find(v.co)[2]
            if d < width: t = 1 - d / width; v.co += v.normal * height * t * t * (3 - 2 * t)
    bm.to_mesh(ob.data); bm.free(); ob.data.update()


def finish(ob, thick=0.004, bevel=0.001, offset=1.0, lip=0.0, lip_width=0.01, segments=2, angle=35, uv=True, weld_dist=0.0003):
    """тонкая поверхность -> деталь: валик по краю (lip), толщина (Solidify с бортиком; offset=1 - наружу, -1 - внутрь),
    фаска на острых рёбрах (Bevel по углу), нормали наружу, гладкость по углу, своя развёртка UVMap"""
    weld(ob, weld_dist)
    if lip: raise_rim(ob, lip, lip_width)
    ref = F.tree(ob)
    if thick > 0:          # use_even_offset НЕ включать: на краях после cut() даёт иглы длиной в метры (проверено)
        m = ob.modifiers.new('solid', 'SOLIDIFY'); m.thickness = thick; m.offset = offset; m.use_rim = True; m.use_even_offset = False
        m.use_quality_normals = True; apply_mod(ob, m)
    if bevel > 0:
        m = ob.modifiers.new('bevel', 'BEVEL'); m.width = bevel; m.segments = segments; m.limit_method = 'ANGLE'; m.angle_limit = math.radians(40)
        m.use_clamp_overlap = True; apply_mod(ob, m)
    recalc_normals(ob); smooth_by_angle(ob, angle)
    far = F.nearest_dist(ref, F.V(ob)).max()
    if far > 3 * (thick + bevel) + 0.002: say(f'SPIKE {ob.name}: a vertex stands {far * 1000:.0f} mm off the surface - look at the picture')
    if uv: unwrap(ob)
    return ob


# =============================================================== 4. shell on the body
_ENV = {}


def envelope(body, voxel=0.008, name=None):
    """гладкая замкнутая "кожа" тела: сварка + воксельная пересборка. Генерат из тысяч оболочек становится одной
    чистой сеткой с нормалями наружу - по ней строятся все оболочки. Одна на тело, хранится."""
    key = (body.name, voxel)
    if key in _ENV and _ENV[key].name in bpy.data.objects: return _ENV[key]
    t = time.time(); e = copy_obj(body, name or f'envelope_{body.name}'); e.vertex_groups.clear(); e.data.materials.clear()
    for l in list(e.data.uv_layers): e.data.uv_layers.remove(l)
    weld(e, 0.0005); e.data.remesh_voxel_size = voxel; e.data.remesh_voxel_adaptivity = 0.0; activate(e); bpy.ops.object.voxel_remesh()
    e.hide_render = True; e.hide_set(True); e['_bvh_src'] = True; _ENV[key] = e
    say(f'envelope {body.name}: voxel {voxel * 1000:.0f} mm, {len(e.data.vertices)} verts, {time.time() - t:.1f} s'); return e


def _box3(a, r):
    for ax in range(3):
        if r < 1: continue
        c = np.cumsum(np.pad(a, [(r + 1, r) if i == ax else (0, 0) for i in range(3)], mode='edge'), axis=ax)
        a = (np.take(c, range(2 * r + 1, c.shape[ax]), axis=ax) - np.take(c, range(0, c.shape[ax] - 2 * r - 1), axis=ax)) / (2 * r + 1)
    return a


def smooth_offset(ob, bvh, level, blur=0.02, h=None, iters=10, relax=3):
    """ГЛАДКАЯ ОБОЛОЧКА ВОКРУГ ТЕЛА: поле расстояний до тела (сетка в габарите детали) размывается на blur метров, и каждая
    точка детали встаёт на уровень `level` этого гладкого поля (шаги по градиенту). Бугры генерата уходят, впадины между
    мышцами перекрываются мостом, а края детали остаются где были по полю. Испробовано и отброшено: сглаживание сетки +
    толчки (мнёт трубу вокруг тела, печатает бугры обратно, у края точки улетают). Возвращает время."""
    t = time.time(); co = F.V(ob); h = h or max(0.005, blur / 3); m = blur * 2 + level + 0.03
    lo = co.min(0) - m; hi = co.max(0) + m; shape = np.ceil((hi - lo) / h).astype(int) + 1
    g = np.stack(np.meshgrid(*[lo[k] + np.arange(shape[k]) * h for k in range(3)], indexing='ij'), -1).reshape(-1, 3)
    r = max(1, int(round(blur / h / 1.7)))
    # расстояния считаются только в полосе вокруг детали (это самое долгое: питоновский цикл по точкам)
    occ = np.zeros(shape); ij = np.clip(((co - lo) / h).round().astype(int), 0, shape - 1); occ[ij[:, 0], ij[:, 1], ij[:, 2]] = 1
    band = _box3(occ, 3 * r + int(level / h) + 2) > 1e-6
    D = np.full(len(g), 0.08); sel = np.where(band.ravel())[0]
    if len(sel): D[sel] = F.signed(bvh, g[sel])[0]
    D = np.clip(D, -0.08, 0.08).reshape(shape)
    # знак по нормали ближайшей грани местами врёт (вогнутые складки): одиночные ошибки правит "голосование" соседей.
    # Чётность лучей по столбцам пробовал - на "коже" генерата не работает (там перекрытые куски), картинка рвалась.
    sg = np.sign(_box3(np.sign(D), 1)); D = np.where(sg != 0, np.abs(D) * sg, D)
    for _ in range(3): D = _box3(D, r)            # три прохода коробкой = почти гаусс

    def samp(P):
        q = np.clip((P - lo) / h, 0, shape - 1.001); i = q.astype(int); f = q - i; out = 0.0
        for dx in (0, 1):
            for dy in (0, 1):
                for dz in (0, 1):
                    w = (f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2])
                    out = out + D[i[:, 0] + dx, i[:, 1] + dy, i[:, 2] + dz] * w
        return out

    def grad(P):
        e = np.eye(3) * h; G = np.stack([samp(P + e[k]) - samp(P - e[k]) for k in range(3)], 1) / (2 * h)
        return G / np.maximum(np.linalg.norm(G, axis=1), 1e-9)[:, None]

    def project(P):
        for _ in range(iters):
            v = samp(P) - level; step = np.clip(v, -2 * h, 2 * h); P = P - grad(P) * step[:, None]
        return P
    L = _smoother(ob); ev = _edges(ob); el = float(np.linalg.norm(co[ev[:, 0]] - co[ev[:, 1]], axis=1).mean())
    # 1) сетку детали сперва разгладить на тот же размах, что и поле: складка под грудью, нависание мышцы - это складки
    #    самой сетки; спроецированные как есть, два склона сходятся на мосту в обратном порядке и мнутся "гармошкой"
    #    (проверено). Цилиндр вокруг торса при этом сжимается на ~1 см - проекция возвращает его на уровень.
    co = L(co, int(np.clip(2 * (1.5 * blur / el) ** 2, 10, 300)))
    me = ob.data; ls = np.empty(len(me.polygons), np.int32); me.polygons.foreach_get('loop_start', ls)
    li = np.empty(len(me.loops), np.int32); me.loops.foreach_get('vertex_index', li); tri = np.c_[li[ls], li[ls + 1], li[ls + 2]]
    fn = lambda c: np.cross(c[tri[:, 1]] - c[tri[:, 0]], c[tri[:, 2]] - c[tri[:, 0]])
    ref = fn(co); co = project(co)
    for _ in range(relax): co = project(L(co, 4))     # выровнять точки вдоль поверхности и вернуть на уровень
    # складки: грань, перевернувшаяся при проекции (два склона впадины сошлись), - её точки и 3 кольца соседей
    # дополнительно разглаживаются и снова ставятся на уровень (без этого под грудью и у края оставалась "гармошка")
    nfix = 0
    for _ in range(6):
        nw = fn(co); bad = (nw * ref).sum(1) <= 0.2 * np.linalg.norm(nw, axis=1) * np.linalg.norm(ref, axis=1)
        if not bad.any(): break
        nfix += int(bad.sum()); sel = np.zeros(len(co), bool); sel[tri[bad].ravel()] = True
        for _ in range(3): s2 = sel.copy(); s2[ev[sel[ev[:, 0]], 1]] = True; s2[ev[sel[ev[:, 1]], 0]] = True; sel = s2
        sm = L(co, 15); co[sel] = sm[sel]; co = project(co)
    if nfix: say(f'smooth_offset {ob.name}: {nfix} folded faces smoothed')
    co = L(co, 12, taubin=True)                       # поле читается по ячейкам сетки - на блестящем металле видна "чешуя"
    F.setV(ob, co); return time.time() - t


def _smoother(ob):
    """сглаживатель сетки: внутренние точки - к среднему соседей, точки края - к среднему соседей ПО КРАЮ (край
    остаётся на месте, но выглаживается в плавную линию). taubin=True - шаг внутрь / шаг наружу, без усадки."""
    ev = _edges(ob); n = len(ob.data.vertices); cnt = np.maximum(np.bincount(ev.ravel(), minlength=n), 1).astype(float)
    bm = bmesh.new(); bm.from_mesh(ob.data); bm.verts.ensure_lookup_table(); pin = np.array([v.is_boundary for v in bm.verts])
    be = np.array([[e.verts[0].index, e.verts[1].index] for e in bm.edges if e.is_boundary], np.int64).reshape(-1, 2); bm.free()
    cb = np.maximum(np.bincount(be.ravel(), minlength=n), 1).astype(float)

    def L(x, k, lam=0.5, mu=-0.53, taubin=False):
        for i in range(k * (2 if taubin else 1)):
            s = np.zeros_like(x); np.add.at(s, ev[:, 0], x[ev[:, 1]]); np.add.at(s, ev[:, 1], x[ev[:, 0]]); avg = s / cnt[:, None]
            if len(be):
                sb = np.zeros_like(x); np.add.at(sb, be[:, 0], x[be[:, 1]]); np.add.at(sb, be[:, 1], x[be[:, 0]]); avg[pin] = (sb / cb[:, None])[pin]
            x = x + (mu if taubin and i % 2 else lam) * (avg - x)
        return x
    return L


def push_clear(ob, bvh, gap, rounds=4):
    """доводка зазора: что ближе gap к телу, уходит наружу. Сначала ГЛАДКИМ пятном (нужный сдвиг расширяется на соседей и
    размывается, всё пятно идёт по своей нормали) - поточечный толчок печатал на броне рёбра и швы тела; последний круг -
    по точкам, там остаются доли миллиметра."""
    co = F.V(ob); ev = _edges(ob); n = len(co); cnt = np.maximum(np.bincount(ev.ravel(), minlength=n), 1).astype(float); me = ob.data
    for r in range(rounds):
        d, nrm = F.signed(bvh, co); need = np.clip(gap - d, 0, 0.02); need[d < -0.03] = 0.0
        if need.max() < 1e-4: break
        if r < rounds - 1:
            for _ in range(3):
                m_ = need.copy(); np.maximum.at(m_, ev[:, 0], need[ev[:, 1]]); np.maximum.at(m_, ev[:, 1], need[ev[:, 0]]); need = m_
            for _ in range(6):
                s = np.zeros(n); np.add.at(s, ev[:, 0], need[ev[:, 1]]); np.add.at(s, ev[:, 1], need[ev[:, 0]]); need = 0.5 * need + 0.5 * s / cnt
            F.setV(ob, co); nv = np.empty(n * 3, np.float32); me.vertices.foreach_get('normal', nv); nv = nv.reshape(-1, 3) @ np.array(ob.matrix_world)[:3, :3].T
            nv /= np.maximum(np.linalg.norm(nv, axis=1), 1e-9)[:, None]; co = co + nv * (need * 1.2)[:, None]
        else:
            k = need > 0; co[k] += nrm[k] * need[k][:, None]
    F.setV(ob, co)


def shell(body, field, gap=0.006, thick=0.004, smooth=0.02, bevel=0.001, lip=0.0, lip_width=0.01, voxel=0.008, margin=0.04,
          name='shell', flare=None, finish_it=True, offset=1.0):
    """ОБОЛОЧКА ПО ТЕЛУ. field - где деталь (f_height, f_plane, f_nearest, f_bones, f_mask и их f_and/f_or).
    gap - зазор до тела (м), thick - толщина, smooth - размытие формы тела в метрах (жёсткая броня 0,02-0,04: мышцы и
    впадины уходят; ткань 0,006-0,012: повторяет тело), lip - валик по краю (м), voxel - шаг "кожи" тела (м, 0,006-0,01),
    flare = dict(z=, k=, cx=, cy=) - раструб ниже z: радиус растёт на k метров на метр вниз.
    Деталь гладкая, не ближе gap к телу; край идёт по нулю поля, ровный."""
    t = time.time(); env = envelope(body, voxel); ob = copy_obj(env, name); ob.hide_set(False); ob.hide_render = False
    if '_bvh_src' in ob: del ob['_bvh_src']
    ob.data.materials.clear()
    co = F.V(ob); _delete_verts(ob, field(co) < -margin)
    # сначала РЕЗАТЬ, потом сглаживать: иначе запас вокруг детали (кусок руки у подмышки) сглаживается вместе с ней
    # в перепонку между рукой и торсом, и после среза она торчит "плавником" (проверено на кирасе)
    cut(ob, field); keep_big(ob, 0.05); holes = fill_small_holes(ob)
    if holes: say(f'shell {name}: {holes} small holes filled')
    if not len(ob.data.vertices): raise RuntimeError(f'{name}: the field selects nothing on the body')
    bkey = ('bvh', env.name)
    if bkey not in _ENV: _ENV[bkey] = F.tree(env)
    smooth_offset(ob, _ENV[bkey], gap + voxel * 0.5 + smooth * 0.15, blur=smooth)
    push_clear(ob, _ENV[bkey], gap * 0.8 + voxel * 0.5)
    if flare:
        co = F.V(ob); z0 = flare['z']; cx, cy = flare.get('cx', 0.0), flare.get('cy', float(np.median(co[:, 1])))
        r = np.hypot(co[:, 0] - cx, co[:, 1] - cy); k = 1 + flare['k'] * np.clip(z0 - co[:, 2], 0, None) / np.maximum(r, 1e-6)
        co[:, 0] = cx + (co[:, 0] - cx) * k; co[:, 1] = cy + (co[:, 1] - cy) * k; F.setV(ob, co)
    if finish_it: finish(ob, thick, bevel, offset=offset, lip=lip, lip_width=lip_width)
    say(f'shell {name}: {tris(ob)} tris, {time.time() - t:.1f} s'); return ob


def fit_report(part, body, n=20000, name=None, bvh=None, tol=0.0005):
    """пробитие и зазор числами: сколько точек поверхности детали внутри тела (лучами, не по нормали), самая глубокая,
    зазор min / 5-й процентиль / медиана по точкам ближе 3 см. FIT PASS = внутри 0 точек (допуск 0,05 %, глубже 1 мм - нет)."""
    name = name or part.name; bvh = bvh or F.tree(body); pts, _ = F.surface_points(part, n)
    d, _ = F.signed(bvh, pts); cand = np.where(d < -tol)[0]; ins = np.zeros(len(pts), bool)
    if len(cand): ins[cand] = F.really_inside(bvh, pts[cand[:4000]]) if len(cand) <= 4000 else True
    out = np.abs(d[~ins]); near = out[out < 0.03]
    r = dict(part=name, tris=tris(part), inside=int(ins.sum()), inside_share=float(ins.mean()), deepest_mm=float(-d[ins].min() * 1000) if ins.any() else 0.0,
             gap_min_mm=float(out.min() * 1000) if len(out) else 0.0, gap_p5_mm=float(np.percentile(near, 5) * 1000) if len(near) else -1,
             gap_med_mm=float(np.median(near) * 1000) if len(near) else -1)
    r['pass'] = bool(r['inside_share'] <= 0.0005 and r['deepest_mm'] < 1.0)
    say(f"FIT {'PASS' if r['pass'] else 'FAIL'} {name}: inside {r['inside']} of {n} pts (deepest {r['deepest_mm']:.1f} mm), "
        f"gap min {r['gap_min_mm']:.1f} / p5 {r['gap_p5_mm']:.1f} / median {r['gap_med_mm']:.1f} mm, {r['tris']} tris")
    return r


# =============================================================== 4b. hard armour by sections (жёсткая броня по сечениям)
def _frame(p0, p1):
    ax = np.asarray(p1, float) - np.asarray(p0, float); L = float(np.linalg.norm(ax)); ax /= L
    fr = np.array((0.0, -1.0, 0.0)) - ax * (-ax[1])               # "перёд" (-Y) поперёк оси
    if np.linalg.norm(fr) < 0.3: fr = np.array((1.0, 0, 0)) - ax * ax[0]
    fr /= np.linalg.norm(fr); return ax, L, fr, np.cross(ax, fr)


def _fourier(S, K):
    F_ = np.fft.rfft(S, axis=1); F_[:, K + 1:] = 0; return np.fft.irfft(F_, n=S.shape[1], axis=1)


def _smooth_rows(S, k):
    for _ in range(k):
        S = np.vstack([S[:1], S, S[-1:]]); S = (S[:-2] + 2 * S[1:-1] + S[2:]) / 4
    return S


def hard_shell(body, p0, p1, keep=None, gap=0.008, harmonics=6, smooth_len=0.06, relief=0.0, keel=0.0, keel_width=25.0,
               step=0.01, angles=96, extend=0.03, voxel=0.006, name='hard', field=None, thick=0.004, bevel=0.0012, lip=0.0025,
               lip_width=0.012, finish_it=True):
    """ЖЁСТКАЯ БРОНЯ ПО СЕЧЕНИЯМ (кираса, наруч, понож, голенище): тело режется кольцами поперёк оси p0 -> p1 (торс -
    вертикаль, конечность - ось кости), каждое кольцо заменяется гладким контуром из `harmonics` гармоник по углу (3-4 -
    почти овал, 6 - объёмная кираса, 10-12 - видны мышцы), контуры сглаживаются вдоль оси на smooth_len метров и
    соединяются в поверхность из четырёхугольников. Складки, швы и бугры генерата в неё не попадают: она их не облегает.
    Контур охватывает тело с зазором gap и нигде не заходит внутрь (проверяется по каждому лучу). relief 0..1 -
    добавить рельеф мышц (смесь с подробным контуром), keel - ребро/киль спереди по центру (м, 0,005-0,015), keel_width -
    его ширина в градусах. keep - поле "какие точки тела считать" (f_nearest(..., ['torso']): руки у подмышек не раздувают
    кирасу). field - где деталь есть (горловина, проймы, низ), режется после. extend - запас колец за концами оси (м)."""
    t0 = time.time(); env = envelope(body, voxel); bkey = ('bvh', env.name)
    if bkey not in _ENV: _ENV[bkey] = F.tree(env)
    bvh = _ENV[bkey]; ax, L, fr, lf = _frame(p0, p1); p0 = np.asarray(p0, float)
    ts = np.arange(-extend, L + extend + 1e-9, step); th = np.linspace(0, 2 * np.pi, angles, endpoint=False)
    dirs = np.cos(th)[:, None] * fr + np.sin(th)[:, None] * lf
    rec = []                                     # (кольцо, угол, расстояние, точка, после пустоты)
    for j, t in enumerate(ts):
        c = p0 + ax * t
        for i in range(angles):
            d = Vector(dirs[i]); o = Vector(c); p = o; last_exit = None; empty = False
            for _ in range(16):
                loc, no, _, _ = bvh.ray_cast(p, d, 0.7)
                if loc is None: break
                Ld = (loc - o).length; p = loc + d * 1e-4
                if no.dot(d) > 0: rec.append((j, i, Ld, loc[:], empty)); last_exit = Ld
                elif last_exit is not None and Ld - last_exit > 0.04: empty = True
    R = np.full((len(ts), angles), np.nan)
    if rec:
        J = np.array([r[0] for r in rec]); I = np.array([r[1] for r in rec]); D = np.array([r[2] for r in rec]); P = np.array([r[3] for r in rec])
        ok = (keep(P) > -0.005) if keep is not None else ~np.array([r[4] for r in rec])
        for j, i, dd in zip(J[ok], I[ok], D[ok]):
            if not (R[j, i] >= dd): R[j, i] = dd
    for j in range(len(ts)):                     # дыры по углу - по соседям; пустое кольцо - как ближайшее
        r = R[j]; v = ~np.isnan(r)
        if v.sum() >= 3: R[j] = np.interp(th, th[v], r[v], period=2 * np.pi)
    good = np.where(~np.isnan(R).any(1))[0]
    if not len(good): raise RuntimeError(f'{name}: no body found around the axis')
    for j in range(len(ts)):
        if np.isnan(R[j]).any(): R[j] = R[good[np.argmin(np.abs(good - j))]]
    need = R + gap + voxel * 0.5; kt = max(1, int(round((smooth_len / step) ** 2 / 4)))

    def envelope_of(K, k):
        S = need.copy()
        for _ in range(40): S = np.maximum(_smooth_rows(_fourier(S, K), k), need)
        return _smooth_rows(_fourier(S, K), k)
    S = envelope_of(harmonics, kt)
    if relief > 0: S = S + relief * (envelope_of(max(harmonics * 2, 12), max(1, kt // 4)) - S)
    for _ in range(12):                          # гарантия: нигде не ближе gap - недостача гладким пятном
        dfc = need - S
        if dfc.max() <= 1e-5: break
        dfc = np.maximum(dfc, 0)
        for _ in range(3): dfc = np.maximum.reduce([dfc, np.roll(dfc, 1, 1), np.roll(dfc, -1, 1), np.vstack([dfc[1:], dfc[-1:]]), np.vstack([dfc[:1], dfc[:-1]])])
        S = S + _smooth_rows(_fourier(dfc, 12), 2) * 1.15 + 1e-5
    if keel:
        dth = np.angle(np.exp(1j * th)); S = S + keel * np.clip(1 - np.abs(dth) / math.radians(keel_width), 0, 1) ** 1.5
    bm = bmesh.new(); G = []
    for j, t in enumerate(ts):
        c = p0 + ax * t; G.append([bm.verts.new(c + dirs[i] * S[j, i]) for i in range(angles)])
    for j in range(len(ts) - 1):
        for i in range(angles): bm.faces.new((G[j][i], G[j][(i + 1) % angles], G[j + 1][(i + 1) % angles], G[j + 1][i]))
    ob = obj_from_bm(bm, name); orient(ob, tuple(p0 + ax * L / 2))
    if field is not None: cut(ob, field); keep_big(ob, 0.05)
    push_clear(ob, bvh, gap * 0.6 + voxel * 0.5)          # верх плеч почти горизонтален: радиальный зазор там не равен настоящему
    if finish_it: finish(ob, thick, bevel, lip=lip, lip_width=lip_width)
    say(f'hard_shell {name}: {len(ts)} rings x {angles}, harmonics {harmonics}, {tris(ob)} tris, {time.time() - t0:.1f} s'); return ob


def torso_axis(body, z0, z1, keep=None):
    """вертикальная ось торса между высотами z0 и z1 (середина сечений): p0, p1 для hard_shell"""
    co = F.V(body); s = co[(co[:, 2] > z0) & (co[:, 2] < z1)]
    if keep is not None: s = s[keep(s) > 0]
    cx = float((np.percentile(s[:, 0], 2) + np.percentile(s[:, 0], 98)) / 2); cy = float((np.percentile(s[:, 1], 2) + np.percentile(s[:, 1], 98)) / 2)
    return (cx, cy, z0), (cx, cy, z1)


# =============================================================== 5. lathe (тело вращения), plates, blade
def resample(points, n=48, smooth=True):
    """ломаная -> n точек; smooth - плавная кривая через точки (Catmull-Rom)"""
    P = np.asarray(points, float)
    if smooth and len(P) > 2:
        Q = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]]); out = []
        for i in range(1, len(Q) - 2):
            p0, p1, p2, p3 = Q[i - 1], Q[i], Q[i + 1], Q[i + 2]
            for t in np.linspace(0, 1, 12, endpoint=False):
                out.append(0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
        out.append(P[-1]); P = np.array(out)
    L = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]; s = np.linspace(0, L[-1], n)
    return np.c_[np.interp(s, L, P[:, 0]), np.interp(s, L, P[:, 1])]


def lathe(profile, segments=64, oval=(1.0, 1.0), name='lathe', n=48, smooth=True, arc=None, axis='Z', center=(0, 0, 0)):
    """ТЕЛО ВРАЩЕНИЯ по профилю [(r, z), ...] - от верхушки/центра к краю (r=0 в начале = закрытая макушка).
    oval=(sx, sy) - овальность, arc=(a0, a1) в градусах - не полный оборот. Нормали - наружу/вверх (выпуклая сторона).
    axis: 'Z' (купол шлема), '-Y' (щит лицом вперёд), 'Y', 'X', '-X'. Тонкая поверхность: дальше cut(...) и finish(...)."""
    pr = resample(profile, n, smooth); full = arc is None
    th = np.linspace(0, 2 * np.pi, segments, endpoint=False) if full else np.radians(np.linspace(arc[0], arc[1], segments))
    bm = bmesh.new(); rings = []
    for r, z in pr:
        if r < 1e-7: rings.append([bm.verts.new((0, 0, z))]); continue
        rings.append([bm.verts.new((r * oval[0] * math.cos(t), r * oval[1] * math.sin(t), z)) for t in th])
    m = segments if full else segments - 1
    for j in range(len(rings) - 1):
        A, B = rings[j], rings[j + 1]
        for i in range(m):
            i2 = (i + 1) % segments
            if len(A) == 1: bm.faces.new((A[0], B[i], B[i2]))
            elif len(B) == 1: bm.faces.new((A[i], B[0], A[i2]))
            else: bm.faces.new((A[i], B[i], B[i2], A[i2]))
    ob = obj_from_bm(bm, name)
    if pr[0, 0] < 1e-7 and pr[-1, 0] < 1e-7: recalc_normals(ob)          # замкнутое (навершие-шар): наружу
    else:      # купол (профиль идёт вниз от макушки) - наружу и вверх; чаша (идёт вверх) - наружу и вниз; плоский диск - в +Z
        dz = pr[-1, 1] - pr[0, 1]; s = 1.0 if dz > 0.05 * max(pr[:, 0].max(), 1e-6) else -1.0; orient(ob, (0, 0, float(pr[0, 1]) + 10.0 * s))
    rot = {'Z': Matrix.Identity(4), '-Y': Matrix.Rotation(math.pi / 2, 4, 'X'), 'Y': Matrix.Rotation(-math.pi / 2, 4, 'X'),
           'X': Matrix.Rotation(math.pi / 2, 4, 'Y'), '-X': Matrix.Rotation(-math.pi / 2, 4, 'Y')}[axis]
    ob.matrix_world = Matrix.Translation(center) @ rot; apply_transform(ob); return ob


def dome_points(rx, ry, rz, z0=0.0, n=24, top=90.0, bottom=0.0):
    """профиль купола-полуэллипса для lathe: от макушки (top=90 град) до bottom (0 = экватор, <0 - ниже)"""
    a = np.radians(np.linspace(top, bottom, n)); return [(max(rx * math.cos(t), 0.0), z0 + rz * math.sin(t)) for t in a]


def outline_plate(points, depth=0.004, bevel=0.0008, plane='xz', name='plate', y=0.0):
    """плоская пластина по контуру (гарда, накладка, бляха): контур на плоскости, толщина depth, фаска"""
    i, j = _PL[plane]; k = 3 - i - j; bm = bmesh.new(); vs = []
    for p in points:
        c = [0.0, 0.0, 0.0]; c[i], c[j], c[k] = p[0], p[1], y - depth / 2; vs.append(bm.verts.new(c))
    f = bm.faces.new(vs); ex = bmesh.ops.extrude_face_region(bm, geom=[f]); nv = [g for g in ex['geom'] if isinstance(g, bmesh.types.BMVert)]
    off = [0.0, 0.0, 0.0]; off[k] = depth; bmesh.ops.translate(bm, verts=nv, vec=off); bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    ob = obj_from_bm(bm, name); return finish(ob, thick=0, bevel=bevel, uv=True)


def blade(length=0.45, width=0.05, thick=0.008, tip=0.1, shape=None, fuller=None, n_len=60, n_w=10, edge=0.0004, name='blade'):
    """КЛИНОК: контур + ромбическое сечение (ребро посередине, к кромке сходит на нет). Вдоль +Z от z=0 (у гарды).
    shape = [(доля длины 0..1, полуширина в м), ...] - свой контур (листовидный, сужение); иначе ровный с остриём длины tip.
    fuller = (от, до, ширина доли, глубина м) - дол вдоль середины."""
    u = np.linspace(0, 1, n_len)
    if shape is not None:
        S = np.asarray(shape, float); hw = np.interp(u, S[:, 0], S[:, 1])
    else:
        z = u * length; k = np.clip((z - (length - tip)) / tip, 0, 1); hw = width / 2 * np.sqrt(np.clip(1 - k * k, 0, 1))
    hw[-1] = 0.0; v = np.linspace(-1, 1, 2 * n_w + 1); bm = bmesh.new(); top, bot = [], []
    for a in range(n_len):
        z = u[a] * length; rt, rb = [], []
        for b, vv in enumerate(v):
            x = vv * hw[a]; tz = thick / 2 * (1 - abs(vv)) * min(1.0, hw[a] / (width / 2) * 1.6) + edge / 2
            if fuller and fuller[0] <= u[a] <= fuller[1] and abs(vv) < fuller[2]:
                tz -= fuller[3] * math.cos(abs(vv) / fuller[2] * math.pi / 2)
            if abs(vv) == 1.0:
                p = bm.verts.new((x, 0.0, z)); rt.append(p); rb.append(p)
            else:
                rt.append(bm.verts.new((x, -tz, z))); rb.append(bm.verts.new((x, tz, z)))
        top.append(rt); bot.append(rb)
    for a in range(n_len - 1):
        for b in range(len(v) - 1):
            bm.faces.new((top[a][b], top[a][b + 1], top[a + 1][b + 1], top[a + 1][b]))
            bm.faces.new((bot[a][b], bot[a + 1][b], bot[a + 1][b + 1], bot[a][b + 1]))
    base = top[0] + bot[0][-2:0:-1]; bm.faces.new(base)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6); bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=1e-7)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces); ob = obj_from_bm(bm, name); smooth_by_angle(ob, 25); unwrap(ob); return ob


def bent_plate(width=0.12, height=0.08, bend_r=0.1, bend2_r=None, nu=24, nv=16, name='plate'):
    """изогнутая пластина (сегмент наплечника, поножа): прямоугольник width x height, согнут вокруг вертикальной оси радиусом
    bend_r (и вокруг горизонтальной - bend2_r). Середина в (0, 0, 0), выпуклость смотрит в -Y. Дальше cut()/finish()."""
    bm = bmesh.new(); G = []
    for j in range(nv + 1):
        row = []
        for i in range(nu + 1):
            s = (i / nu - 0.5) * width; t = (j / nv - 0.5) * height; a = s / bend_r; x = bend_r * math.sin(a); y = -bend_r * math.cos(a) + bend_r; z = t
            if bend2_r: y += t * t / (2 * bend2_r)
            row.append(bm.verts.new((x, y, z)))
        G.append(row)
    for j in range(nv):
        for i in range(nu): bm.faces.new((G[j][i], G[j][i + 1], G[j + 1][i + 1], G[j + 1][i]))
    ob = obj_from_bm(bm, name); orient(ob, (0, bend_r, 0)); return ob


def lames(center, radii, count=4, el_top=70.0, el_step=18.0, overlap=5.0, az=(-80.0, 80.0), grow=0.06, thick=0.003, bevel=0.0008,
          lip=0.0012, name='lames', axis_rot=None):
    """НАЛОЖЕННЫЕ ПЛАСТИНЫ (наплечник, наколенник из сегментов): полосы на эллипсоиде center/radii, сверху вниз, по
    углу возвышения el_top - k*el_step, каждая заходит на следующую на overlap град и на grow (доля) крупнее - лежит
    поверх. az - охват по кругу (0 = смотрит в -Y). axis_rot - поворот всей стопки (Matrix 3x3 или None)."""
    parts = []
    for k in range(count):
        e1 = el_top - k * el_step; e0 = e1 - el_step - overlap; R = np.array(radii, float) * (1 + grow * k)
        bm = bmesh.new(); nu, nv = 40, 10; G = []
        for j in range(nv + 1):
            e = math.radians(e0 + (e1 - e0) * j / nv); row = []
            for i in range(nu + 1):
                a = math.radians(az[0] + (az[1] - az[0]) * i / nu)
                row.append(bm.verts.new((R[0] * math.cos(e) * math.sin(a), -R[1] * math.cos(e) * math.cos(a), R[2] * math.sin(e))))
            G.append(row)
        for j in range(nv):
            for i in range(nu): bm.faces.new((G[j][i], G[j][i + 1], G[j + 1][i + 1], G[j + 1][i]))
        p = obj_from_bm(bm, f'{name}_{k}'); orient(p, (0, 0, 0)); finish(p, thick, bevel, lip=lip, lip_width=0.008, uv=False); parts.append(p)
    ob = join(parts, name)
    M = Matrix.Translation(center) @ (axis_rot.to_4x4() if axis_rot is not None else Matrix.Identity(4)); ob.matrix_world = M; apply_transform(ob); unwrap(ob); return ob


def rivet_mesh(bm, pos, nrm, r=0.004, h=0.0025, seg=10):
    """заклёпка-купол в bmesh (позиция на поверхности, нормаль наружу)"""
    n = Vector(nrm).normalized(); q = n.to_track_quat('Z', 'Y'); P = Vector(pos); rings = []
    for k, a in enumerate(np.linspace(0, math.pi / 2, 4)):
        rr, zz = r * math.cos(a), h * math.sin(a) - 0.0006
        if k == 3: rings.append([bm.verts.new(P + q @ Vector((0, 0, zz)))]); continue
        rings.append([bm.verts.new(P + q @ Vector((rr * math.cos(t), rr * math.sin(t), zz))) for t in np.linspace(0, 2 * math.pi, seg, endpoint=False)])
    faces = [bm.faces.new(rings[0][::-1])]
    for j in range(3):
        A, B = rings[j], rings[j + 1]
        for i in range(seg):
            i2 = (i + 1) % seg
            faces.append(bm.faces.new((A[i], A[i2], B[0])) if len(B) == 1 else bm.faces.new((A[i], A[i2], B[i2], B[i])))
    return faces


def add_rivets(ob, points, normals, r=0.004, h=0.0025, seg=10, mat_index=1):
    """добавляет заклёпки в меш детали (отдельные островки; материал mat_index - второй слот, например латунь)"""
    bm = bmesh.new(); bm.from_mesh(ob.data)
    for p, n in zip(points, normals):
        for f in rivet_mesh(bm, p, n, r, h, seg): f.material_index = mat_index; f.smooth = True
    bm.to_mesh(ob.data); bm.free(); ob.data.update()


# =============================================================== 6. strips round the waist (юбка из полос)
def _radial(bvh, cx, cy, theta, z, reach=0.7, keep=None):
    """самая дальняя точка тела по лучу от вертикальной оси (cx, cy) на высоте z под углом theta (0 = вперёд, -Y).
    keep - поле "что считать телом под юбкой" (f_nearest(seg, ['torso', 'thigh_L', 'thigh_R'])): кисть и предплечье не в счёт."""
    d = Vector((math.sin(theta), -math.cos(theta), 0.0)); o = Vector((cx, cy, z)); best = 0.0; p = o; last_exit = None
    for _ in range(16):
        loc, no, idx, dist = bvh.ray_cast(p, d, reach)
        if loc is None: break
        L = (loc - o).length; p = loc + d * 1e-4
        if no.dot(d) > 0:                                   # выход из тела
            if keep is None or keep(np.array([loc[:]]))[0] > -0.005: best = L; last_exit = L
        elif keep is None and last_exit is not None and L - last_exit > 0.04: break   # дальше пусто, потом кисть в A-позе
    return best


def strips(body, z_top, length=0.25, count=14, width=None, thick=0.004, gap=0.01, arc=(-180.0, 180.0), layers=1, end='round',
           end_r=0.5, flare=0.12, jitter=0.5, seed=1, rivets=3, rivet_r=0.004, rivet_h=0.0025, bevel=0.0008, name='strips', axis=None,
           layer_step=0.006, layer_len=0.85, keep=None):
    """ПОЛОСЫ ПО КРУГУ (птеруги, юбка из ремней, бахрома): от высоты z_top вниз на length, count штук в секторе arc
    (градусы, 0 = перед). Висят как ткань: не заходят внутрь того, что выше (бёдра, ягодицы), + gap; flare - раструб.
    end: 'round' | 'point' | 'square'. layers=2 - второй слой короче, в промежутках, поверх. jitter 0..1 - разброс
    (угол, длина, наклон, поворот), чтобы не было "под копирку". rivets - заклёпок на полосе (второй материал)."""
    rng = np.random.default_rng(seed); env = envelope(body); bkey = ('bvh', env.name)
    if bkey not in _ENV: _ENV[bkey] = F.tree(env)
    bvh = _ENV[bkey]; co = F.V(body)
    if axis is None:
        s = co[np.abs(co[:, 2] - z_top) < 0.02]; s = s[np.abs(s[:, 0]) < 0.25]; cx, cy = float(np.median(s[:, 0])), float((s[:, 1].min() + s[:, 1].max()) / 2)
    else: cx, cy = axis
    a0, a1 = math.radians(arc[0]), math.radians(arc[1]); full = abs((arc[1] - arc[0]) - 360) < 1e-6
    step = (a1 - a0) / (count if full else max(count - 1, 1))
    R0 = np.mean([_radial(bvh, cx, cy, t, z_top, keep=keep) for t in np.linspace(0, 2 * np.pi, 24, endpoint=False)])
    width = width or (abs(step) * (R0 + gap) * 0.92)
    bm = bmesh.new(); lay = bm.verts.layers.float.new('_sv'); rv_p, rv_n = [], []; nu, nl = 8, max(12, int(length / 0.01))
    for L in range(layers):
        for k in range(count):
            t0 = a0 + step * (k + 0.5 * L) + (rng.random() - 0.5) * 0.25 * jitter * step
            Lk = length * (layer_len if L else 1.0) * (1 + (rng.random() - 0.5) * 0.12 * jitter)
            lean = (rng.random() - 0.5) * 0.08 * jitter; twist = (rng.random() - 0.5) * 0.10 * jitter
            ss = np.linspace(-0.5, 0.5, nu + 1) * width * 1.15; tt = np.linspace(0, Lk * 1.04, nl + 1)
            # профиль "висит": по каждой колонке - накопленный максимум радиуса тела сверху вниз
            Rcol = np.zeros((nu + 1, nl + 1))
            for i, s_ in enumerate(ss):
                th = t0 + s_ / (R0 + gap); run = 0.0
                for j, tz in enumerate(tt): run = max(run, _radial(bvh, cx, cy, th, z_top - tz, keep=keep)); Rcol[i, j] = run
            Rcol = np.maximum.accumulate(Rcol, axis=1)
            G = []; vals = []
            for j, tz in enumerate(tt):
                row = []
                for i, s_ in enumerate(ss):
                    th = t0 + s_ / (R0 + gap); r = Rcol[i, j] + gap + L * layer_step + flare * tz + lean * tz + twist * s_
                    row.append(bm.verts.new((cx + r * math.sin(th), cy - r * math.cos(th), z_top - tz)))
                    hw = width / 2; ds = abs(s_) ; rc = end_r * hw
                    if end == 'round':
                        qx = max(ds - (hw - rc), 0.0); qz = max(tz - (Lk - rc), 0.0); fv = min(rc - math.hypot(qx, qz), hw - ds)
                    elif end == 'point':
                        tip = max(end_r * width, 1e-4); fv = min(hw - ds, hw * (Lk - tz) / tip - ds)
                    else: fv = min(hw - ds, Lk - tz)
                    vals.append(fv)
                G.append(row)
            for j in range(nl):
                for i in range(nu): bm.faces.new((G[j][i], G[j + 1][i], G[j + 1][i + 1], G[j][i + 1]))
            for row, vrow in zip(G, np.array(vals).reshape(nl + 1, nu + 1)):
                for v, x in zip(row, vrow): v[lay] = float(x)
            for q in range(rivets):
                tz = Lk * (0.18 + 0.64 * q / max(rivets - 1, 1)) if rivets > 1 else Lk * 0.5
                th = t0; j = min(int(tz / (Lk * 1.04) * nl), nl); r = Rcol[nu // 2, j] + gap + L * layer_step + flare * tz + lean * tz + thick
                rv_p.append((cx + r * math.sin(th), cy - r * math.cos(th), z_top - tz)); rv_n.append((math.sin(th), -math.cos(th), flare + lean))
    fvals = np.array([v[lay] for v in bm.verts]); bm.verts.layers.float.remove(lay); ob = obj_from_bm(bm, name)
    cut(ob, fvals); orient(ob, (cx, cy, z_top - length / 2)); finish(ob, thick, bevel, offset=1.0, uv=False)
    if rivets: add_rivets(ob, rv_p, rv_n, rivet_r, rivet_h)
    unwrap(ob); say(f'strips {name}: {count} x {layers} layer(s), width {width * 1000:.0f} mm, {tris(ob)} tris'); return ob


# =============================================================== 7. relief from a height picture
def decal_uv(ob, rect, side='front', name='decal'):
    """развёртка-проекция: картинка ложится на деталь, как проектор. rect = (a0, b0, a1, b1) в метрах мира на плоскости вида:
    front/back - (x, z), left/right - (y, z), top - (x, y). Для back и left картинка зеркалится как при взгляде с той стороны."""
    me = ob.data; uvl = me.uv_layers.get(name) or me.uv_layers.new(name=name); co = F.V(ob)
    li = np.empty(len(me.loops), np.int32); me.loops.foreach_get('vertex_index', li); p = co[li]; a0, b0, a1, b1 = rect
    A, B = {'front': (p[:, 0], p[:, 2]), 'back': (-p[:, 0], p[:, 2]), 'right': (-p[:, 1], p[:, 2]), 'left': (p[:, 1], p[:, 2]), 'top': (p[:, 0], p[:, 1])}[side]
    if side == 'back': a0, a1 = -a1, -a0
    if side == 'right': a0, a1 = -a1, -a0
    uv = np.c_[(A - a0) / (a1 - a0), (B - b0) / (b1 - b0)].astype(np.float32); uvl.data.foreach_set('uv', uv.ravel())
    if 'UVMap' in me.uv_layers: me.uv_layers.active = me.uv_layers['UVMap']; me.uv_layers['UVMap'].active_render = True
    return name


_FACE = {'front': (0, -1, 0), 'back': (0, 1, 0), 'left': (1, 0, 0), 'right': (-1, 0, 0), 'top': (0, 0, 1)}


def relief_geometry(ob, height_png, rect, depth=0.003, side='front', subdiv=1, facing=0.3, name='relief'):
    """РЕЛЬЕФ НАСТОЯЩЕЙ ГЕОМЕТРИЕЙ (крупные формы): белое на картинке выдавливается наружу на depth. Сдвигаются только
    точки, смотрящие в сторону side (внутренняя стенка не трогается). subdiv - сколько раз уплотнить сетку."""
    decal_uv(ob, rect, side, 'decal')
    if subdiv:
        m = ob.modifiers.new('sub', 'SUBSURF'); m.subdivision_type = 'SIMPLE'; m.levels = m.render_levels = subdiv; apply_mod(ob, m)
    me = ob.data; nrm = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get('normal', nrm); nrm = nrm.reshape(-1, 3)
    vg = ob.vertex_groups.get('_relief') or ob.vertex_groups.new(name='_relief'); idx = np.where(nrm @ np.array(_FACE[side]) > facing)[0].tolist()
    vg.add(idx, 1.0, 'REPLACE')
    tex = bpy.data.textures.new(name, 'IMAGE'); tex.image = bpy.data.images.load(height_png, check_existing=True); tex.extension = 'CLIP'
    tex.image.colorspace_settings.name = 'Non-Color'
    m = ob.modifiers.new('relief', 'DISPLACE'); m.texture = tex; m.texture_coords = 'UV'; m.uv_layer = 'decal'; m.strength = depth; m.mid_level = 0.0
    m.direction = 'NORMAL'; m.vertex_group = '_relief'; apply_mod(ob, m)
    if ob.vertex_groups.get('_relief'): ob.vertex_groups.remove(ob.vertex_groups['_relief'])
    drop_extra_uvs(ob); return ob


# =============================================================== 8. materials (Cycles nodes) and baking into textures
PRESETS = {
    'dark_steel': dict(color=(0.035, 0.036, 0.04), metal=1.0, rough=0.42, edge=(0.40, 0.40, 0.42), edge_rough=0.26, cav=(0.008, 0.008, 0.009), cav_rough=0.65, grain=0.25, grain_scale=90, wear=1.0),
    'steel': dict(color=(0.55, 0.56, 0.58), metal=1.0, rough=0.24, edge=(0.85, 0.85, 0.87), edge_rough=0.12, cav=(0.10, 0.09, 0.08), cav_rough=0.6, grain=0.12, grain_scale=140, wear=1.0),
    'leather': dict(color=(0.10, 0.055, 0.03), metal=0.0, rough=0.62, edge=(0.26, 0.16, 0.09), edge_rough=0.78, cav=(0.025, 0.012, 0.008), cav_rough=0.7, grain=0.6, grain_scale=380, wear=1.0),
    'cloth': dict(color=(0.30, 0.38, 0.52), metal=0.0, rough=0.9, edge=(0.45, 0.50, 0.58), edge_rough=0.95, cav=(0.08, 0.09, 0.12), cav_rough=0.95, grain=0.5, grain_scale=0, wear=0.6, weave=600),
    'gold': dict(color=(0.86, 0.62, 0.22), metal=1.0, rough=0.28, edge=(1.0, 0.86, 0.52), edge_rough=0.14, cav=(0.12, 0.07, 0.02), cav_rough=0.6, grain=0.1, grain_scale=140, wear=1.0),
    'brass': dict(color=(0.62, 0.44, 0.19), metal=1.0, rough=0.34, edge=(0.92, 0.76, 0.45), edge_rough=0.18, cav=(0.08, 0.05, 0.02), cav_rough=0.65, grain=0.12, grain_scale=140, wear=1.0),
}


def _sock(node, name, kind=None, out=False):
    for s in (node.outputs if out else node.inputs):
        if s.name == name and (kind is None or s.type == kind) and s.enabled: return s
    raise KeyError(f'{node.bl_idname}: no socket {name} {kind}')


def material(kind='dark_steel', name=None, color=None, wear=None, relief=None, base_fn=None, edge_radius=0.003, cavity=0.025, scale=1.0):
    """МАТЕРИАЛ: тёмная сталь, сталь, кожа, ткань, золото, латунь. Потёртость по острым краям (узел Bevel), затемнение в
    углублениях (узел AO), зерно/царапины/плетение - рельефом. Видно ТОЛЬКО в Cycles и при запекании: перед экспортом
    обязательно bake_textures(). relief = (картинка высот, имя UV-слоя decal, глубина м) - чеканка в карту нормалей."""
    P = dict(PRESETS[kind]); P['color'] = color or P['color']; P['wear'] = P['wear'] if wear is None else wear
    m = bpy.data.materials.new(name or kind); m.use_nodes = True; nt = m.node_tree; N = nt.nodes; Lk = nt.links.new
    bs = next(n for n in N if n.type == 'BSDF_PRINCIPLED'); bs.location = (600, 0)

    def node(t, x, y, **kw):
        n = N.new(t); n.location = (x, y)
        for k, v in kw.items(): setattr(n, k, v)
        return n

    def mixc(fac, a, b, x, y):
        n = node('ShaderNodeMix', x, y, data_type='RGBA'); Lk(fac, _sock(n, 'Factor', 'VALUE'))
        for s, v in ((_sock(n, 'A', 'RGBA'), a), (_sock(n, 'B', 'RGBA'), b)):
            if isinstance(v, tuple): s.default_value = (*v, 1.0)
            else: Lk(v, s)
        return _sock(n, 'Result', 'RGBA', out=True)

    def mixf(fac, a, b, x, y):
        n = node('ShaderNodeMix', x, y, data_type='FLOAT'); Lk(fac, _sock(n, 'Factor', 'VALUE'))
        for s, v in ((_sock(n, 'A', 'VALUE'), a), (_sock(n, 'B', 'VALUE'), b)):
            if isinstance(v, (int, float)): s.default_value = v
            else: Lk(v, s)
        return _sock(n, 'Result', 'VALUE', out=True)

    def mrange(src, a, b, c, d, x, y):
        n = node('ShaderNodeMapRange', x, y); n.inputs['From Min'].default_value = a; n.inputs['From Max'].default_value = b
        n.inputs['To Min'].default_value = c; n.inputs['To Max'].default_value = d; n.clamp = True; Lk(src, n.inputs['Value']); return n.outputs['Result']
    tc = node('ShaderNodeTexCoord', -1400, 0)
    nz = node('ShaderNodeTexNoise', -1200, 300); nz.inputs['Scale'].default_value = 18 * scale; nz.inputs['Detail'].default_value = 6; Lk(tc.outputs['Object'], nz.inputs['Vector'])
    nz2 = node('ShaderNodeTexNoise', -1200, 0); nz2.inputs['Scale'].default_value = 70 * scale; nz2.inputs['Detail'].default_value = 3; Lk(tc.outputs['Object'], nz2.inputs['Vector'])
    bev = node('ShaderNodeBevel', -1200, -300); bev.inputs['Radius'].default_value = edge_radius; bev.samples = 8
    geo = node('ShaderNodeNewGeometry', -1200, -500)
    dot = node('ShaderNodeVectorMath', -1000, -350, operation='DOT_PRODUCT'); Lk(bev.outputs['Normal'], dot.inputs[0]); Lk(geo.outputs['Normal'], dot.inputs[1])
    edge = mrange(_sock(dot, 'Value', out=True), 0.995, 0.90, 0.0, 1.0, -800, -350)
    brk = mrange(nz2.outputs['Fac'], 0.38, 0.62, 0.0, 1.0, -800, -150)
    em = node('ShaderNodeMath', -600, -250, operation='MULTIPLY'); Lk(edge, em.inputs[0]); Lk(brk, em.inputs[1])
    ew = node('ShaderNodeMath', -450, -250, operation='MULTIPLY'); Lk(em.outputs[0], ew.inputs[0]); ew.inputs[1].default_value = P['wear']; ew.use_clamp = True
    ao = node('ShaderNodeAmbientOcclusion', -1000, -650); ao.inputs['Distance'].default_value = cavity; ao.samples = 16; ao.only_local = True
    cav = mrange(ao.outputs['AO'], 1.0, 0.35, 0.0, 1.0, -800, -650)
    var = mrange(nz.outputs['Fac'], 0.3, 0.7, 0.0, 1.0, -800, 250)
    if base_fn is not None: c1 = base_fn(nt)          # цвет из картинки (project_material)
    else: c1 = mixc(mrange(var, 0, 1, 0, 0.35, -600, 300), tuple(P['color']), tuple(c * 0.7 for c in P['color']), -400, 300)
    c2 = mixc(ew.outputs[0], c1, P['edge'], -200, 200); c3 = mixc(mrange(cav, 0, 1, 0, 0.85, -300, -600), c2, P['cav'], 0, 100)
    Lk(c3, bs.inputs['Base Color'])
    r1 = mrange(nz.outputs['Fac'], 0.3, 0.7, P['rough'] - 0.07, P['rough'] + 0.07, -400, -50)
    r2 = mixf(ew.outputs[0], r1, P['edge_rough'], -200, -50); r3 = mixf(cav, r2, P['cav_rough'], 0, -100); Lk(r3, bs.inputs['Roughness'])
    bs.inputs['Metallic'].default_value = P['metal']
    # высоты для рельефа: зерно / плетение / картинка
    hsum = None
    if P.get('grain_scale'):
        g = node('ShaderNodeTexVoronoi' if kind == 'leather' else 'ShaderNodeTexNoise', -1000, 600); Lk(tc.outputs['Object'], g.inputs['Vector'])
        g.inputs['Scale'].default_value = P['grain_scale'] * scale
        hsum = mrange(g.outputs['Distance'] if kind == 'leather' else g.outputs['Fac'], 0, 1, 0, P['grain'], -800, 600)
    if P.get('weave'):
        w1 = node('ShaderNodeTexWave', -1000, 800, wave_type='BANDS', bands_direction='X'); w2 = node('ShaderNodeTexWave', -1000, 1000, wave_type='BANDS', bands_direction='Y')
        for w in (w1, w2): Lk(tc.outputs['UV'], w.inputs['Vector']); w.inputs['Scale'].default_value = P['weave'] * scale
        ws = node('ShaderNodeMath', -800, 900, operation='MAXIMUM'); Lk(w1.outputs['Fac'], ws.inputs[0]); Lk(w2.outputs['Fac'], ws.inputs[1]); hsum = mrange(ws.outputs[0], 0, 1, 0, P['grain'], -650, 900)
    bump = node('ShaderNodeBump', 300, -300); bump.inputs['Strength'].default_value = 0.35; bump.inputs['Distance'].default_value = 0.0006
    if hsum is not None: Lk(hsum, bump.inputs['Height'])
    nrm_out = bump.outputs['Normal']
    if relief:
        img, uvname, depth = relief[:3]; uvn = node('ShaderNodeUVMap', -400, 900, uv_map=uvname)
        it = node('ShaderNodeTexImage', -200, 900, extension='CLIP', interpolation='Cubic'); it.image = bpy.data.images.load(img, check_existing=True); it.image.colorspace_settings.name = 'Non-Color'
        Lk(uvn.outputs['UV'], it.inputs['Vector']); b2 = node('ShaderNodeBump', 450, -150); b2.inputs['Strength'].default_value = 1.0; b2.inputs['Distance'].default_value = depth
        Lk(it.outputs['Color'], b2.inputs['Height']); Lk(bump.outputs['Normal'], b2.inputs['Normal']); nrm_out = b2.outputs['Normal']
    Lk(nrm_out, bs.inputs['Normal'])
    return m


def project_material(ob, kind, front, back=None, rect=None, split_y=None, name=None, wear=None):
    """ЦВЕТ ИЗ КАРТИНКИ: картинка спереди (и сзади) проецируется на деталь, поверх - потёртость и углубления материала kind.
    rect = (x0, z0, x1, z1) - какие метры покрывает картинка (из ortho_shot); без него - габарит детали. Потом bake_textures:
    цвет запекается в собственную развёртку детали, проекции уходят."""
    co = F.V(ob)
    if rect is None: rect = (float(co[:, 0].min()), float(co[:, 2].min()), float(co[:, 0].max()), float(co[:, 2].max()))
    decal_uv(ob, rect, 'front', 'proj_front')
    if back: decal_uv(ob, rect, 'back', 'proj_back')

    def build(nt):
        N = nt.nodes
        u1 = N.new('ShaderNodeUVMap'); u1.uv_map = 'proj_front'; i1 = N.new('ShaderNodeTexImage'); i1.image = bpy.data.images.load(front, check_existing=True); i1.extension = 'EXTEND'
        nt.links.new(u1.outputs['UV'], i1.inputs['Vector']); col = i1.outputs['Color']
        if back:
            u2 = N.new('ShaderNodeUVMap'); u2.uv_map = 'proj_back'; i2 = N.new('ShaderNodeTexImage'); i2.image = bpy.data.images.load(back, check_existing=True); i2.extension = 'EXTEND'
            nt.links.new(u2.outputs['UV'], i2.inputs['Vector']); geo = N.new('ShaderNodeNewGeometry'); sp = N.new('ShaderNodeSeparateXYZ'); nt.links.new(geo.outputs['Normal'], sp.inputs[0])
            mr = N.new('ShaderNodeMapRange'); mr.inputs['From Min'].default_value = -0.25; mr.inputs['From Max'].default_value = 0.25; nt.links.new(sp.outputs['Y'], mr.inputs['Value'])
            mx = N.new('ShaderNodeMix'); mx.data_type = 'RGBA'; nt.links.new(mr.outputs['Result'], _sock(mx, 'Factor', 'VALUE'))
            nt.links.new(col, _sock(mx, 'A', 'RGBA')); nt.links.new(i2.outputs['Color'], _sock(mx, 'B', 'RGBA')); col = _sock(mx, 'Result', 'RGBA', out=True)
        return col
    return material(kind, name=name or f'{ob.name}_proj', wear=wear, base_fn=build)


def set_material(ob, *mats):
    ob.data.materials.clear()
    for m in mats: ob.data.materials.append(m)


def bake_textures(ob, px=1024, name=None, out_dir=None, samples=4, margin=8):
    """ЗАПЕКАНИЕ: всё, что даёт материал (цвет, потёртость, углубления, металл, шероховатость, рельеф), - в текстуры по
    собственной развёртке детали (слой UVMap). Итог - простой материал, который glTF понимает: цвет, metal-rough
    (G - шероховатость, B - металл), нормали. Картинки упакованы в .blend и уйдут в GLB."""
    t = time.time(); name = name or ob.name; me = ob.data
    if 'UVMap' not in me.uv_layers: unwrap(ob)
    me.uv_layers.active = me.uv_layers['UVMap']; me.uv_layers['UVMap'].active_render = True
    sc = bpy.context.scene; sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'; sc.cycles.samples = samples
    try: sc.cycles.use_denoising = False
    except Exception: pass
    bk = sc.render.bake; bk.use_selected_to_active = False; bk.margin = margin; bk.use_clear = True; bk.target = 'IMAGE_TEXTURES'
    mats = [m for m in me.materials if m]
    imgs = {}
    for k in ('color', 'rough', 'metal', 'normal'):
        im = bpy.data.images.new(f'{name}_{k}', px, px, alpha=False); im.colorspace_settings.name = 'sRGB' if k == 'color' else 'Non-Color'; imgs[k] = im
    activate(ob)

    def target(img):
        for m in mats:
            nt = m.node_tree; n = nt.nodes.get('_bake') or nt.nodes.new('ShaderNodeTexImage'); n.name = '_bake'; n.image = img
            for x in nt.nodes: x.select = False
            n.select = True; nt.nodes.active = n

    def via_emission(sock_name):
        undo = []
        for m in mats:
            nt = m.node_tree; out = next(n for n in nt.nodes if n.type == 'OUTPUT_MATERIAL' and n.is_active_output)
            bs = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'); old = out.inputs['Surface'].links[0].from_socket if out.inputs['Surface'].links else None
            em = nt.nodes.new('ShaderNodeEmission'); em.inputs['Strength'].default_value = 1.0; inp = bs.inputs[sock_name]
            if inp.links: nt.links.new(inp.links[0].from_socket, em.inputs['Color'])
            else:
                v = inp.default_value; em.inputs['Color'].default_value = (v, v, v, 1) if isinstance(v, float) else tuple(v)
            nt.links.new(em.outputs['Emission'], out.inputs['Surface']); undo.append((nt, em, out, old))
        return undo

    def restore(undo):
        for nt, em, out, old in undo:
            nt.nodes.remove(em)
            if old is not None: nt.links.new(old, out.inputs['Surface'])
    for k, sock in (('color', 'Base Color'), ('rough', 'Roughness'), ('metal', 'Metallic')):
        target(imgs[k]); u = via_emission(sock); bpy.ops.object.bake(type='EMIT'); restore(u)
    target(imgs['normal']); bk.normal_space = 'TANGENT'; bpy.ops.object.bake(type='NORMAL')
    # metal-rough как в glTF: G - шероховатость, B - металл
    def pix(im):
        a = np.empty(px * px * 4, np.float32); im.pixels.foreach_get(a); return a.reshape(-1, 4)
    R, Mt = pix(imgs['rough']), pix(imgs['metal']); orm = np.ones_like(R); orm[:, 1] = R[:, 0]; orm[:, 2] = Mt[:, 0]
    im = bpy.data.images.new(f'{name}_mr', px, px, alpha=False); im.colorspace_settings.name = 'Non-Color'; im.pixels.foreach_set(orm.ravel()); imgs['mr'] = im
    for k in ('rough', 'metal'): bpy.data.images.remove(imgs.pop(k))
    m = bpy.data.materials.new(f'{name}_baked'); m.use_nodes = True; nt = m.node_tree; N = nt.nodes; bs = next(n for n in N if n.type == 'BSDF_PRINCIPLED')
    tc = N.new('ShaderNodeTexImage'); tc.image = imgs['color']; nt.links.new(tc.outputs['Color'], bs.inputs['Base Color'])
    tm = N.new('ShaderNodeTexImage'); tm.image = imgs['mr']; sp = N.new('ShaderNodeSeparateColor'); nt.links.new(tm.outputs['Color'], sp.inputs['Color'])
    nt.links.new(sp.outputs['Green'], bs.inputs['Roughness']); nt.links.new(sp.outputs['Blue'], bs.inputs['Metallic'])
    tn = N.new('ShaderNodeTexImage'); tn.image = imgs['normal']; nm = N.new('ShaderNodeNormalMap'); nt.links.new(tn.outputs['Color'], nm.inputs['Color']); nt.links.new(nm.outputs['Normal'], bs.inputs['Normal'])
    for k, im in imgs.items():
        if out_dir:
            os.makedirs(out_dir, exist_ok=True); im.filepath_raw = os.path.join(out_dir, f'{name}_{k}.png').replace('\\', '/'); im.file_format = 'PNG'; im.save()
        im.pack()
    me.materials.clear(); me.materials.append(m)
    for p in me.polygons: p.material_index = 0
    drop_extra_uvs(ob); say(f'bake {name}: {px}px color/mr/normal, {time.time() - t:.1f} s'); return m


# =============================================================== 9. decimate, export, reimport, renders
def decimate_to(ob, target, name=None):
    """упростить до target треугольников; печатает, насколько ушёл силуэт (мм) - если p95 больше 1-2 мм, мало"""
    n0 = tris(ob)
    if n0 <= target: return 0.0
    ref = copy_obj(ob, '_ref'); m = ob.modifiers.new('dec', 'DECIMATE'); m.ratio = target / n0; m.use_collapse_triangulate = True; apply_mod(ob, m)
    bvh = F.tree(ob); pts, _ = F.surface_points(ref, 20000); d = F.nearest_dist(bvh, pts); bpy.data.objects.remove(ref, do_unlink=True)
    say(f'decimate {name or ob.name}: {n0} -> {tris(ob)} tris, shape moved p95 {np.percentile(d, 95) * 1000:.2f} mm, max {d.max() * 1000:.2f} mm')
    return float(np.percentile(d, 95))


def export_glb(objs, path, image_format='JPEG'):
    """деталь(и) в GLB с текстурами внутри (JPEG - файл меньше; 'AUTO' = PNG; 'WEBP' договор тоже допускает)"""
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True); activate(objs[0], *objs[1:])
    bpy.ops.export_scene.gltf(filepath=path, export_format='GLB', use_selection=True, export_apply=True, export_image_format=image_format)
    say(f'export {os.path.basename(path)}: {os.path.getsize(path) // 1024} KB'); return path


def reimport_check(path):
    """открыть GLB заново и проверить, что у каждого меша есть цвет, metal-rough и нормали картинками"""
    before = set(bpy.data.objects); bpy.ops.import_scene.gltf(filepath=path); new = [o for o in bpy.data.objects if o not in before]; ok = True; rep = []
    for o in new:
        if o.type != 'MESH': continue
        for m in o.data.materials:
            bs = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None) if m and m.node_tree else None
            def img_of(sock):
                if bs is None or not bs.inputs[sock].links: return None
                n = bs.inputs[sock].links[0].from_node
                for _ in range(3):
                    if n.type == 'TEX_IMAGE': return n.image
                    lk = [l for s in n.inputs for l in s.links]
                    if not lk: return None
                    n = lk[0].from_node
                return None
            got = {s: img_of(s) for s in ('Base Color', 'Roughness', 'Normal')}
            rep.append(f"{o.name}/{m.name if m else None}: " + ', '.join(f"{k} {v.size[0] if v else 'NONE'}" for k, v in got.items()))
            ok &= all(got.values())
    for o in new: bpy.data.objects.remove(o, do_unlink=True)
    say(f"REIMPORT {'PASS' if ok else 'FAIL'} {os.path.basename(path)}: " + '; '.join(rep)); return ok


def _engine(sc, engine):
    if engine == 'EEVEE':
        for e in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):
            try: sc.render.engine = e; return e
            except TypeError: pass
    if engine == 'WORKBENCH': sc.render.engine = 'BLENDER_WORKBENCH'; return 'WORKBENCH'
    sc.render.engine = 'CYCLES'; sc.cycles.samples = 24; sc.cycles.device = 'CPU'; return 'CYCLES'


def render_views(objs, path, yaws=(0, 90, 180, 270), el=8, res=480, cols=2, engine='EEVEE', pad=1.12, center=None, size=None):
    """кадры детали с нескольких сторон одним листом PNG (yaw 0 = спереди, 90 = слева от персонажа). Остальное прячется."""
    sc = bpy.context.scene; hid = {o.name: o.hide_render for o in bpy.data.objects}
    for o in bpy.data.objects:
        if o.type == 'MESH': o.hide_render = o not in objs
    dg = bpy.context.evaluated_depsgraph_get(); pts = []
    for o in objs: pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    P = np.array(pts); lo, hi = P.min(0), P.max(0); c = Vector(center) if center else Vector((lo + hi) / 2); S = size or float(max(hi - lo)) * pad
    _engine(sc, engine); sc.view_settings.view_transform = 'Standard'; sc.render.film_transparent = False
    sc.render.resolution_x = sc.render.resolution_y = res; sc.render.resolution_percentage = 100
    if not sc.world: sc.world = bpy.data.worlds.new('hp_world')
    w = sc.world; w.use_nodes = True; bg = w.node_tree.nodes.get('Background')
    if bg: bg.inputs[0].default_value = (0.32, 0.33, 0.36, 1); bg.inputs[1].default_value = 0.8
    if 'hp_sun' not in bpy.data.objects:
        s1 = bpy.data.objects.new('hp_sun', bpy.data.lights.new('hp_sun', 'SUN')); s1.data.energy = 3.0; link(s1)
        s2 = bpy.data.objects.new('hp_fill', bpy.data.lights.new('hp_fill', 'SUN')); s2.data.energy = 0.8; link(s2)
    cd = bpy.data.cameras.get('hp_cam') or bpy.data.cameras.new('hp_cam'); cd.type = 'ORTHO'; cd.ortho_scale = S; cd.clip_end = 100
    cam = bpy.data.objects.get('hp_cam') or link(bpy.data.objects.new('hp_cam', cd)); sc.camera = cam
    tiles = []; tmp = path + '_tmp.png'
    for yaw in yaws:
        a, b = math.radians(yaw), math.radians(el)
        cam.location = c + Vector((math.sin(a) * math.cos(b), -math.cos(a) * math.cos(b), math.sin(b))) * 20
        cam.rotation_euler = (c - cam.location).to_track_quat('-Z', 'Y').to_euler()
        for nm, off, en in (('hp_sun', 35, 3.0), ('hp_fill', -120, 0.8)):
            l = bpy.data.objects[nm]; l.rotation_euler = (math.radians(50), 0, a + math.radians(off))
        sc.render.filepath = tmp; bpy.ops.render.render(write_still=True)
        im = bpy.data.images.load(tmp, check_existing=False); px = np.empty(res * res * 4, np.float32); im.pixels.foreach_get(px); bpy.data.images.remove(im); tiles.append(px.reshape(res, res, 4))
    rows = int(math.ceil(len(tiles) / cols)); sheet = np.ones((rows * res, cols * res, 4), np.float32)
    for i, t in enumerate(tiles):
        r, k = i // cols, i % cols; sheet[(rows - 1 - r) * res:(rows - r) * res, k * res:(k + 1) * res] = t
    im = bpy.data.images.new('hp_sheet', cols * res, rows * res, alpha=False); im.pixels.foreach_set(sheet.ravel()); im.filepath_raw = path; im.file_format = 'PNG'; im.save(); bpy.data.images.remove(im)
    try: os.remove(tmp)
    except OSError: pass
    for o in bpy.data.objects:
        if o.name in hid: o.hide_render = hid[o.name]
    say('render', path); return path


def ortho_shot(objs, path, side='front', px=1024, pad=1.05):
    """кадр спереди/сзади в известных метрах - подложка для маски и для картинки-проекции. Пишет рядом <path>.json с rect.
    Нарисованное поверх этого кадра (в Tripo3D Agentic Canvas) ложится обратно через f_mask / project_material с тем же rect."""
    P = np.concatenate([F.V(o) for o in objs]); lo, hi = P.min(0), P.max(0); cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
    S = float(max(hi[0] - lo[0], hi[2] - lo[2])) * pad; rect = (cx - S / 2, cz - S / 2, cx + S / 2, cz + S / 2)
    render_views(objs, path, yaws=(0 if side == 'front' else 180,), el=0, res=px, cols=1, engine='WORKBENCH', center=(cx, (lo[1] + hi[1]) / 2, cz), size=S)
    json.dump({'rect': rect, 'side': side}, open(path + '.json', 'w')); return rect


# =============================================================== 11. JSON runner
def field_from_json(spec, ctx):
    if isinstance(spec, list): return f_and(*[field_from_json(s, ctx) for s in spec])
    (k, v), = spec.items()
    if k == 'height': return f_height(*v)
    if k == 'plane': return f_plane(v['point'], v['normal'])
    if k == 'sphere': return f_sphere(v['center'], v['r'], v.get('inside', True))
    if k == 'ellipsoid': return f_ellipsoid(v['center'], v['radii'], v.get('inside', True))
    if k == 'poly': return f_poly(v['points'], v.get('plane', 'xz'), v.get('inside', True))
    if k == 'hole': return f_hole(v['points'], v.get('plane', 'xz'), v.get('side', 'front'), v.get('at', 0.0))
    if k == 'side': return f_side(v['side'], v.get('at', 0.0))
    if k == 'mask': return f_mask(v['image'], v['rect'], v.get('back'), v.get('split_y'), v.get('blur', 2))
    if k == 'bones': return f_bones(ctx['body'], v['groups'], v.get('level', 0.5))
    if k == 'nearest':
        if 'segments' not in ctx: ctx['segments'] = segments_from_rig(ctx['rig']) if ctx.get('rig') else segments_from_marks(marks(ctx['body']))
        return f_nearest(ctx['segments'], v['keep'])
    if k == 'not': return f_not(field_from_json(v, ctx))
    if k == 'or': return f_or(*[field_from_json(s, ctx) for s in v])
    raise KeyError('unknown field ' + k)


def run_json(path):
    """шаги из JSON: {"body": "...glb", "rigged": false, "out": "папка", "steps": [{"op": "shell", "name": "x", ...}, ...]}
    op: shell | strips | lathe | blade | lames | cut | finish | material | project_material | bake | relief | export | render | fit | decimate"""
    S = json.load(open(path, encoding='utf-8')); out = S.get('out', os.path.dirname(path)); os.makedirs(out, exist_ok=True); ctx = {}
    clear_scene()
    if S.get('body'):
        if S.get('rigged'):
            rig, ms = load_rigged(S['body']); ctx['rig'] = rig; ctx['body'] = ms.get(S.get('body_name', 'body')) or max(ms.values(), key=lambda o: len(o.data.vertices))
        else: ctx['body'] = load_body(S['body'])
    obj = lambda n: bpy.data.objects[n]
    P = lambda p: p if os.path.isabs(p) else os.path.join(out, p)
    for st in S['steps']:
        st = dict(st); op = st.pop('op'); name = st.pop('name', None); tgt = st.pop('target', None); t = time.time()
        if 'field' in st: st['field'] = field_from_json(st['field'], ctx)
        if 'keep' in st: st['keep'] = field_from_json(st['keep'], ctx)
        if op == 'shell': shell(ctx['body'], name=name, **st)
        elif op == 'hard_shell': hard_shell(ctx['body'], name=name, **st)
        elif op == 'strips': strips(ctx['body'], name=name, **st)
        elif op == 'lathe': o = lathe(name=name, **{k: v for k, v in st.items() if k not in ('finish',)}); finish(o, **st.get('finish', {})) if 'finish' in st else None
        elif op == 'blade': blade(name=name, **st)
        elif op == 'lames': lames(name=name, **st)
        elif op == 'cut': cut(obj(tgt), st['field'])
        elif op == 'finish': finish(obj(tgt), **st)
        elif op == 'material': set_material(obj(tgt), *[material(**m) for m in (st['materials'] if 'materials' in st else [st])])
        elif op == 'project_material': set_material(obj(tgt), project_material(obj(tgt), **st))
        elif op == 'relief': relief_geometry(obj(tgt), **st)
        elif op == 'bake': bake_textures(obj(tgt), out_dir=P(st.pop('out_dir', 'textures')), **st)
        elif op == 'decimate': decimate_to(obj(tgt), st['tris'])
        elif op == 'fit': fit_report(obj(tgt), ctx['body'])
        elif op == 'export': export_glb([obj(n) for n in st['targets']], P(st['path']), st.get('image_format', 'JPEG')); reimport_check(P(st['path']))
        elif op == 'render': render_views([obj(n) for n in st['targets']], P(st['path']), **{k: v for k, v in st.items() if k not in ('targets', 'path')})
        else: raise KeyError('unknown op ' + op)
        say(f'step {op} {name or tgt or ""}: {time.time() - t:.1f} s')
    if S.get('save_blend'): bpy.ops.wm.save_as_mainfile(filepath=P(S['save_blend']))


if __name__ == '__main__' and '--' in sys.argv:
    _a = sys.argv[sys.argv.index('--') + 1:]
    if _a and _a[0].endswith('.json'): run_json(_a[0])
