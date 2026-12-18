# Custom player models

Play as your own character: a rigged model made in Blender, shown in place of Claire or Chris like the imported
models ([ACTORS.md](ACTORS.md#you-appear-as), [IMPORT_OUTBREAK.md](IMPORT_OUTBREAK.md#conversion)). It moves with the
game's own motions (Chris's, or Claire's), holds the weapons in its own hand and is seen in cutscenes in place of the
character played.

## Steps

1. **Export** with `pc/tools/blender_cvxm.py` (Blender 4.2 or newer):
   * in Blender: open your `.blend`, Scripting tab, Open `blender_cvxm.py`, Run Script. It writes `<file name>.rxcs` next
     to the `.blend` (settings: `OPTIONS` at the top of the script);
   * or from a shell: `blender -b MyModel.blend --python pc/tools/blender_cvxm.py -- --out MyModel.rxcs --name "My Model"`
     (with the `bpy` module from PyPI: `python3 pc/tools/blender_cvxm.py MyModel.blend --out MyModel.rxcs`).
2. **Copy** the `.rxcs` into `mods/import/custom/` next to the game (the import folder: F1's `import_dir`, if set).
   The file name may only have letters, digits and `_`.
3. **Start** the game: it converts the file into `mods/import/custom/<name>/<name>.cvxm` (again whenever the `.rxcs`
   is newer, or was converted by an older version of the game: `<name>/version.txt`) and lists it in "Character Model" (F1, F3, the lobby's MODEL page, GAME SETUP > CHARACTERS) under
   **Custom Models**. The log (`recvx.log`) says why a file was refused.

Options: `--name` (the name in the lists), `--female` (Claire's motions), `--scale` (game units per Blender unit,
default 10: real size) or `--height` (the head joint's height in metres), `--max-verts` (default 8000; at most 12288),
`--stretch`, `--slim`, `--head`, `--arms` (proportions: the body taller, body and limbs narrower, the head
scaled, the arms longer; e.g. `--stretch 1.6 --slim 0.75 --head 0.7 --arms 1.3` turns a chibi into a person's
height), `--tex-size` (largest texture side, default 512), `--texdir` (where the textures are), `--exclude OBJECT`,
`--bone ROLE=BONE`.

## What the model needs

* **An armature** with deforming bones, and meshes deformed by it (an Armature modifier, or parented to a bone). Other
  meshes are left out (the script lists them): a prop that is not attached to the rig, for example.
* **Hands, feet and a head** the script can find by name (`hand`/`wrist`, `foot`/`feet`/`ankle`, `head`); everything
  else is found between them: forearm, upper arm and clavicle above each hand, shin and thigh above each foot, the
  pelvis where the legs meet, the chest where the arms meet the spine, the spine and neck in between. Left and right
  come from where the bones are, not from their names. Fingers, toes, twist and extra spine bones give their weights
  to the nearest of these above them. The script prints the mapping; `--bone hand_r=MyHand` overrides one (roles:
  `pelvis spine chest neck head clav_r arm_r forearm_r hand_r clav_l arm_l forearm_l hand_l thigh_r shin_r foot_r
  thigh_l shin_l foot_l`).
* **Any facing and rest pose**: the forward direction comes from the feet; a T- or A-pose is turned into the game's
  rest pose (upper arms nearly level, legs nearly straight), the mesh with it by its weights.
* **Textures**: each material's Base Color image, packed in the `.blend` or found by its file name next to the
  `.blend`, in a `Textures` folder there or one level up, or in `--texdir`. A material without one is drawn in its
  flat colour (a glowing material in its emission colour). At most 16 materials; normal, roughness and metallic maps
  are not used (the game lights the model as its own).

## Fitted to the game's rig

The game finds the arms, legs and spine of a model from where its joints are (`actor_glue.c rig_build`); a model it
cannot map stands in its rest pose (a T-pose) and the character's own weapon hands stay drawn. The conversion makes
two fits for that: the pelvis node at least 0.6 units (6 cm) above the hip joints (a pelvis bone at the hips' height,
as a short or round body has, hid the legs), and a clavicle that starts far from the chest (high on the shoulders) moved
a tenth of the way from the chest to the shoulder joint (else it took the shoulder's role). The joints below them stay
where they are.

## Limits

* No blinking or talking face, no finger poses.
* Co-op: the partner sees the character played (as with the other imports).
* Weapons sit in the model's right hand node; very small or very large characters hold them where their hands are.
* Cloth, hair and capes follow their bones rigidly (no physics).

## The `.rxcs` file

Written by the script, read by `pc/src/import/custom.c` (its layout is described there): the 20-node skeleton
(offsets, bind angles 0), the vertices in the game's units (y up, facing +z) with up to 4 weights each, the triangles
and the textures as RGBA. The game converts it with the importers' writer (`impmodel.c imp_write_cvxm`); the textures
get the global indices `0xB00000 + k`. Tested by ctest `import`.
