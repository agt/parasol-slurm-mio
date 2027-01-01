"""The film, for Blender: blender -b --factory-startup -P scene.py -- DIRECTORY COMMAND ...

  frames CAMERA FIRST LAST    pictures DIRECTORY/CAMERA/0001.png and so on. One that is there already is left alone, so that a job
                              that starts again only does the rest
  poster SEED                 one large picture, DIRECTORY/poster/SEED.exr, with noise that depends on SEED
  merge COUNT                 all of these pictures added up: DIRECTORY/poster.png

FRAMES is the length of the film, WIDTH that of a picture, SAMPLES the rays for each point of it. It stops if there is no GPU, unless CPU_TOO=1.
"""
import csv
import os
import socket
import sys
import time

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rock

FRAMES, WIDTH, SAMPLES = (int(os.environ.get(n, d)) for n, d in (("FRAMES", 1440), ("WIDTH", 3840), ("SAMPLES", 512)))
RADIUS = 10                                     # of the station
DISH = np.array([0.45, -0.75, 0.48]) / np.linalg.norm([0.45, -0.75, 0.48])


def use_gpu():
    """OptiX is the fastest, but needs libraries that a pod has only with NVIDIA_DRIVER_CAPABILITIES=all. CUDA works without."""
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.refresh_devices()
        except (TypeError, ValueError):
            continue
        found = [d for d in prefs.devices if d.type == kind]
        if found:
            for d in prefs.devices:
                d.use = d.type == kind
            bpy.context.scene.cycles.device = "GPU"
            return f"{kind} {found[0].name}"
    if os.environ.get("CPU_TOO") != "1":
        sys.exit("Blender finds no GPU here. Look at nvidia-smi, and at NVIDIA_DRIVER_CAPABILITIES")
    return "CPU"


def mesh(name, points, quads, light, material):
    """light: how bright each point is."""
    m = bpy.data.meshes.new(name)
    m.vertices.add(len(points))
    m.vertices.foreach_set("co", points.astype("f4").ravel())
    m.loops.add(quads.size)
    m.loops.foreach_set("vertex_index", quads.astype("i4").ravel())
    m.polygons.add(len(quads))
    m.polygons.foreach_set("loop_start", np.arange(0, quads.size, 4, dtype="i4"))
    m.attributes.new("light", "FLOAT", "POINT").data.foreach_set("value", light.astype("f4"))
    m.update(calc_edges=True)
    m.materials.append(material)
    thing = bpy.data.objects.new(name, m)
    bpy.context.collection.objects.link(thing)
    return thing


def material(name, dark, bright, metal, rough, glow=0.0):
    """Between two colours, by the light of the points. With glow, points of more than 1 shine themselves."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    n, link = m.node_tree.nodes, m.node_tree.links.new
    shader = n["Principled BSDF"]
    a = n.new("ShaderNodeAttribute")
    a.attribute_name = "light"
    ramp = n.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color, ramp.color_ramp.elements[1].color = (*dark, 1), (*bright, 1)
    link(a.outputs["Fac"], ramp.inputs["Fac"])
    link(ramp.outputs["Color"], shader.inputs["Base Color"])
    shader.inputs["Metallic"].default_value, shader.inputs["Roughness"].default_value = metal, rough
    if glow:
        over = n.new("ShaderNodeMath")
        over.operation, over.inputs[1].default_value = "GREATER_THAN", 1.5
        times = n.new("ShaderNodeMath")
        times.operation, times.inputs[1].default_value = "MULTIPLY", glow
        link(a.outputs["Fac"], over.inputs[0])
        link(over.outputs[0], times.inputs[0])
        link(times.outputs[0], shader.inputs["Emission Strength"])
        shader.inputs["Emission Color"].default_value = (1, 0.82, 0.5, 1)
    return m


def shining(name, colour, strength):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    shader = m.node_tree.nodes["Principled BSDF"]
    shader.inputs["Emission Color"].default_value, shader.inputs["Emission Strength"].default_value = (*colour, 1), strength
    return m


def station():
    """A ball of armour plates in three sizes, with a trench around it, a dish, and lit windows."""
    rock.GRID = int(os.environ.get("PLATES", 900))
    d, quads = rock.sides()
    up, around = np.arcsin(np.clip(d[:, 2], -1, 1)), np.arctan2(d[:, 1], d[:, 0])
    high, shade = np.zeros(len(d)), np.zeros(len(d))
    for rows, size in ((14, 0.10), (44, 0.06), (130, 0.035)):
        row = np.floor((up / np.pi + 0.5) * rows)
        long = np.maximum(4, np.round(2 * rows * np.cos((row + 0.5) / rows * np.pi - np.pi / 2)))
        cell = row * 7919 + np.floor((around / (2 * np.pi) + 0.5) * long)
        some = np.modf(np.abs(np.sin(cell * 12.9898 + rows) * 43758.5453))[0]
        high += some * size
        shade += some / 3
    lit = (np.random.default_rng(1).random(len(d)) < 0.012) & (shade < 0.55)
    trench = np.abs(up) < 0.022
    high[trench] = -0.45
    away = np.arccos(np.clip(d @ DISH, -1, 1)) / 0.36
    inside = away < 1
    high[inside] = -2.0 * (1 - away[inside] ** 2) + 0.03 * (np.floor(away[inside] * 9) % 2)
    shade[inside], lit[inside | trench] = 0.6, False
    mesh("station", d * (RADIUS + high)[:, None], quads, np.where(lit, 2.0, shade * 0.9), material("armour", (0.10, 0.11, 0.13), (0.42, 0.44, 0.47), 0.75, 0.42, glow=9))


def way(camera, t):
    """Where the camera is, and what it looks at. t goes from 0 to 1."""
    s = t * t * (3 - 2 * t)
    if camera == "a":                           # from far away, through the rocks, to the dish
        far, turn = 62 - 41 * s, -2.7 + 1.75 * s
        return np.array([np.cos(turn), np.sin(turn), 0.10 + 0.32 * s]) * far, DISH * 5 * s
    turn = -1.2 + 2.4 * t                       # b: low over the plates, along the trench
    at = np.array([np.cos(turn), np.sin(turn), 0.09]) * (RADIUS + 2.4)
    return at, np.array([np.cos(turn + 0.55), np.sin(turn + 0.55), 0.0]) * (RADIUS - 0.4)


def rocks(directory):
    with np.load(directory + "/rocks.npz") as f:
        points, light = f["points"], f["light"]
    rng = np.random.default_rng(7)
    count, each = light.shape
    size = 0.25 + 1.6 * rng.random(count) ** 3
    place = np.zeros((count, 3))
    path = np.array([way(c, t)[0] for c in "ab" for t in np.linspace(0, 1, 400)])
    for i in range(count):
        while True:
            turn, far = rng.uniform(0, 2 * np.pi), rng.uniform(17, 62)
            p = np.array([np.cos(turn) * far, np.sin(turn) * far, rng.normal(0, 0.13 * far) + 0.12 * far])
            if np.linalg.norm(path - p, axis=1).min() > size[i] * 1.7 + 0.5:
                break
        place[i] = p
    rock.GRID = round((each / 6) ** 0.5) - 1
    quads = rock.sides()[1]
    points = points * size[:, None, None] + place[:, None, :]
    mesh("rocks", points.reshape(-1, 3), (quads[None] + np.arange(count)[:, None, None] * each).reshape(-1, 4), light.ravel(),
         material("stone", (0.012, 0.010, 0.009), (0.30, 0.26, 0.22), 0.0, 0.9))


def sky():
    world = bpy.data.worlds.new("space")
    bpy.context.scene.world = world
    world.use_nodes = True
    n, link = world.node_tree.nodes, world.node_tree.links.new
    where, stars, ramp = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeTexVoronoi"), n.new("ShaderNodeValToRGB")
    stars.inputs["Scale"].default_value = 170
    ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[0].color = 0.0, (1, 1, 1, 1)
    ramp.color_ramp.elements[1].position, ramp.color_ramp.elements[1].color = 0.075, (0.0012, 0.0014, 0.0025, 1)
    link(where.outputs["Generated"], stars.inputs["Vector"])
    link(stars.outputs["Distance"], ramp.inputs["Fac"])
    link(ramp.outputs["Color"], n["Background"].inputs["Color"])
    for colour, strength, at in (((1, 0.93, 0.82), 5.0, (-0.9, -0.55, 0.45)), ((0.35, 0.5, 1), 0.35, (0.8, 0.7, -0.3))):
        sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
        sun.data.color, sun.data.energy, sun.data.angle = colour, strength, 0.01
        sun.rotation_euler = Vector(at).to_track_quat("Z", "Y").to_euler()
        bpy.context.collection.objects.link(sun)


def beam():
    middle = Vector(DISH * (RADIUS + 58))
    bpy.ops.mesh.primitive_cylinder_add(radius=0.16, depth=120, location=middle, rotation=Vector(DISH).to_track_quat("Z", "Y").to_euler())
    ray = bpy.context.object
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1, location=Vector(DISH * (RADIUS - 1.2)))
    ball = bpy.context.object
    for thing in (ray, ball):
        thing.data.materials.append(shining("beam", (0.10, 1, 0.25), 9))
    return ray, ball


def film(directory, samples):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.preferences.addon_enable(module="cycles")
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    device = use_gpu()
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = WIDTH, WIDTH * 9 // 16, 100
    scene.cycles.samples, scene.cycles.use_adaptive_sampling, scene.cycles.use_denoising = samples, False, False
    scene.cycles.max_bounces, scene.cycles.sample_clamp_indirect = 6, 4
    scene.render.use_persistent_data = True     # the scene stays on the GPU from one picture to the next
    scene.view_settings.view_transform = "AgX"
    station(), rocks(directory), sky()
    scene.camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    scene.camera.data.lens, scene.camera.data.clip_end = 32, 1000
    bpy.context.collection.objects.link(scene.camera)
    return scene, device, beam()


def pose(scene, lights, camera, t):
    at, to = (Vector(v) for v in way(camera, t))
    scene.camera.location, scene.camera.rotation_euler = at, (to - at).to_track_quat("-Z", "Y").to_euler()
    fire = 0.0 if camera == "b" else min(max((t - 0.84) / 0.08, 0), 1)          # first the ball grows, then the ray is there
    ray, ball = lights
    ray.hide_render, ball.hide_render = fire < 1, fire <= 0
    ball.scale = [0.05 + 0.75 * fire] * 3


def render(scene, path, kind, depth):
    """Whole or not at all."""
    part = f"{os.path.dirname(path)}/.{os.environ.get('SLURM_JOB_ID', os.getpid())}.{os.path.basename(path)}"
    scene.render.image_settings.file_format, scene.render.image_settings.color_mode, scene.render.image_settings.color_depth = kind, "RGB", depth
    scene.render.filepath = part
    bpy.ops.render.render(write_still=True)
    os.rename(part, path)


def frames(directory, camera, first, last):
    todo = [f for f in range(first, last + 1) if not os.path.exists(f"{directory}/{camera}/{f:04}.png")]
    print(f"frames {first} to {last}: {len(todo)} to do", flush=True)
    if not todo:
        return
    scene, device, lights = film(directory, SAMPLES)
    print("on", device, flush=True)
    task = "_".join(filter(None, (os.environ.get("SLURM_ARRAY_JOB_ID", "0"), os.environ.get("SLURM_ARRAY_TASK_ID", "0"), os.environ.get("SLURM_RESTART_COUNT", "0"))))
    with open(f"{directory}/log/{task}.csv", "a", buffering=1) as f:
        for frame in todo:
            start = time.time()
            pose(scene, lights, camera, (frame - 1) / max(FRAMES - 1, 1))
            scene.cycles.seed = frame
            render(scene, f"{directory}/{camera}/{frame:04}.png", "PNG", "8")
            csv.writer(f).writerow([camera, frame, round(time.time() - start, 1), socket.gethostname(), device])


def poster(directory, seed):
    scene, device, lights = film(directory, SAMPLES)
    pose(scene, lights, "a", 0.97)
    scene.cycles.seed = seed
    render(scene, f"{directory}/poster/{seed}.exr", "OPEN_EXR", "32")
    print("poster", seed, "on", device, flush=True)


def merge(directory, count):
    """The noise of N pictures added up is smaller by the root of N, if each is really another one. So this shows that all GPUs did work of their own."""
    halves, first = [0, 0], []
    for i in range(count):
        image = bpy.data.images.load(f"{directory}/poster/{i}.exr")
        pixels = np.empty(len(image.pixels), "f4")
        image.pixels.foreach_get(pixels)
        width, height = image.size
        bpy.data.images.remove(image)
        halves[i % 2] = halves[i % 2] + pixels
        first += [pixels] if i < 2 else []
    if count > 1:
        noise = lambda a, b: float(np.mean(np.sort(np.abs(a - b))[: int(len(a) * 0.99)]))        # without the few points that are far too bright
        one, all_ = noise(*first), noise(halves[0] / ((count + 1) // 2), halves[1] / (count // 2))
        print(f"poster: the noise of two halves is {all_ / one:.3f} of that of two single pictures, and {(2 / count) ** 0.5:.3f} is right", flush=True)
        if one == 0 or all_ / one > 1.4 * (2 / count) ** 0.5:
            sys.exit("poster: some of the pictures are the same")
    whole = bpy.data.images.new("poster", width, height, float_buffer=True)
    whole.pixels.foreach_set(sum(halves) / count)
    scene = bpy.context.scene
    scene.view_settings.view_transform = "AgX"
    scene.render.image_settings.file_format = "PNG"
    whole.save_render(f"{directory}/poster.png", scene=scene)


if __name__ == "__main__":
    where, command, *rest = sys.argv[sys.argv.index("--") + 1:]
    if command == "frames":
        frames(where, rest[0], int(rest[1]), int(rest[2]))
    else:
        {"poster": poster, "merge": merge}[command](where, int(rest[0]))
