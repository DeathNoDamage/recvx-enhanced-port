/* Custom player models: your own rigged character, exported from Blender by pc/tools/blender_cvxm.py as a .rxcs file
   (docs/CUSTOM_MODELS.md). The game converts each <import dir>/custom/<name>.rxcs into <import dir>/custom/<name>/<name>.cvxm
   with the importers' writer (impmodel.c imp_write_cvxm) and lists it in "Character Model" under "Custom Models".

   .rxcs layout (little endian):
     0  "RXCS", u32 version (1), u32 nodes (20: the converted skeleton's roles, below), u32 vertices, u32 triangles,
        u32 textures, u32 flags (bit 0: moves with Claire's motions, else Chris's), u32 0
    32  char name[48] (UTF-8, 0-terminated): the name in the model lists
    80  nodes: i32 parent, float t[3] (the rest offset from the parent; bind angles are 0)
        vertices: float pos[3], nrm[3], uv[2] (v down, 0..1), u8 node[4], float w[4]
        triangles: u32 v[3], i32 texture (-1: none)
        textures: u32 w, h (powers of two, 8..1024), then w * h RGBA8 (alpha 0..255)
   Model space: the game's units (10 per metre), y up, the character facing +z, its right at -x (as the importers'
   models before imp_write_cvxm turns them); the limbs in Code: Veronica's rest pose (the exporter poses them). */
#include "import.h"
#include "impmodel.h"
#include "../host/fileio.h"
#include <SDL3/SDL.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void host_log(const char* fmt, ...);

#define RXCS_MAGIC 0x53435852u   /* "RXCS" */
#define RXCS_NODES 20
/* the converter's version, kept in <id>/version.txt: a .cvxm of another version is converted again. 1: the first; 2: the pelvis
   raised over the hips and the clavicles moved to the chest for the game's rig (models of version 1 like that stood in a T-pose) */
#define CUSTOM_CONVERT_VERSION 2
#define RXCS_VERTS CVXM_VERTS
#define RXCS_TRIS 65536

/* the converted skeleton (uc.c's roles up to the face): root, pelvis, spine, chest, neck, head, right clavicle,
   shoulder, elbow, wrist, the left ones, right hip, knee, ankle, the left ones */
static const signed char rxcs_parent[RXCS_NODES] = { -1, 0, 1, 2, 3, 4, 3, 6, 7, 8, 3, 10, 11, 12, 1, 14, 15, 1, 17, 18 };

static uint32_t rd32(const unsigned char* p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static float rdf(const unsigned char* p) { uint32_t u = rd32(p); float f; memcpy(&f, &u, 4); return f; }
static int bad(float f) { return f != f || f > 1e6f || f < -1e6f; }

int custom_read(const unsigned char* d, size_t n, ImpModel* m, char* name, int nn, int* female, char* err, int en)
{
    memset(m, 0, sizeof(*m));
    if (n < 80 || rd32(d) != RXCS_MAGIC) { snprintf(err, en, "not a custom model file"); return 0; }
    if (rd32(d + 4) != 1) { snprintf(err, en, "version %u (this build reads 1)", rd32(d + 4)); return 0; }
    uint32_t nodes = rd32(d + 8), nv = rd32(d + 12), nt = rd32(d + 16), ntex = rd32(d + 20);
    if (nodes != RXCS_NODES) { snprintf(err, en, "%u nodes (%d expected)", nodes, RXCS_NODES); return 0; }
    if (!nv || nv > RXCS_VERTS) { snprintf(err, en, "%u vertices (1..%d)", nv, RXCS_VERTS); return 0; }
    if (!nt || nt > RXCS_TRIS) { snprintf(err, en, "%u triangles (1..%d)", nt, RXCS_TRIS); return 0; }
    if (ntex > IMP_TEX) { snprintf(err, en, "%u textures (at most %d)", ntex, IMP_TEX); return 0; }
    size_t need = 80 + 16 * (size_t)nodes + 52 * (size_t)nv + 16 * (size_t)nt;
    if (n < need) { snprintf(err, en, "file cut short"); return 0; }
    if (name && nn > 0) {
        int l = 0;
        while (l < 47 && l < nn - 1 && d[32 + l]) l++;
        memcpy(name, d + 32, (size_t)l);
        name[l] = 0;
        for (int i = 0; i < l; i++) if ((unsigned char)name[i] < 32 || name[i] == '|') name[i] = ' ';
    }
    if (female) *female = rd32(d + 24) & 1;
    const unsigned char* p = d + 80;
    m->nn = (int)nodes;
    for (int i = 0; i < m->nn; i++, p += 16) {
        ImpNode* x = &m->node[i];
        x->parent = (int)rd32(p);
        if (x->parent != rxcs_parent[i]) { snprintf(err, en, "node %d: parent %d (%d expected)", i, x->parent, rxcs_parent[i]); return 0; }
        for (int c = 0; c < 3; c++) if (bad(x->t[c] = rdf(p + 4 + 4 * c))) { snprintf(err, en, "node %d: bad offset", i); return 0; }
        x->q[3] = 1;
        x->keep = 1;
    }
    for (int s = 14; s <= 17; s += 3)   /* the hips at least 0.6 below the pelvis node: the game's rig (actor_glue.c rig_build) takes a
        child of the pelvis for a leg only from 0.5 below it, else the model stays in its rest pose. Short or round bodies (a
        pelvis bone at the hip joints' height) get the pelvis node raised, the nodes below it kept where they were */
        if (m->node[s].t[1] > -0.6f) {
            float up = m->node[s].t[1] + 0.6f;
            m->node[1].t[1] += up;
            for (int i = 2; i < m->nn; i++) if (m->node[i].parent == 1) m->node[i].t[1] -= up;
        }
    for (int s = 6; s <= 10; s += 4) {   /* the clavicle near the chest: the rig maps an arm's clavicle, shoulder and elbow to the nodes
        nearest 3%, 35% and 68% of the way from the chest to the hand; a clavicle bone starting high on the shoulders (a robe's,
        a cartoon's) lies at a third of the way and would take the shoulder's role (the arm then bends at the collar). Its node
        moved a tenth of the way to the shoulder joint (at least 0.2 out: the rig's arms start sideways from 0.15), the shoulder
        joint kept in place */
        float *c = m->node[s].t, *sh = m->node[s + 1].t, *el = m->node[s + 2].t, *wr = m->node[s + 3].t;
        float a = sqrtf(c[0] * c[0] + c[1] * c[1] + c[2] * c[2]), tot = a;
        tot += sqrtf(sh[0] * sh[0] + sh[1] * sh[1] + sh[2] * sh[2]) + sqrtf(el[0] * el[0] + el[1] * el[1] + el[2] * el[2]) +
               sqrtf(wr[0] * wr[0] + wr[1] * wr[1] + wr[2] * wr[2]);
        if (tot <= 0 || a / tot <= 0.15f) continue;
        float j[3], n[3];
        for (int k = 0; k < 3; k++) { j[k] = c[k] + sh[k]; n[k] = 0.1f * j[k]; }
        if (fabsf(n[0]) < 0.2f) n[0] = j[0] < 0 ? -0.2f : 0.2f;
        for (int k = 0; k < 3; k++) { c[k] = n[k]; sh[k] = j[k] - n[k]; }
    }
    m->nv = (int)nv;
    m->pos = malloc(12 * (size_t)nv); m->nrm = malloc(12 * (size_t)nv); m->uv = malloc(8 * (size_t)nv);
    m->jnt = malloc(4 * (size_t)nv); m->wgt = malloc(16 * (size_t)nv);
    m->idx = malloc(sizeof(int) * 3 * (size_t)nt); m->strip = malloc(sizeof(ImpStrip) * (size_t)nt);
    if (!m->pos || !m->nrm || !m->uv || !m->jnt || !m->wgt || !m->idx || !m->strip) { imp_free(m); snprintf(err, en, "out of memory"); return 0; }
    for (uint32_t v = 0; v < nv; v++, p += 52) {
        for (int c = 0; c < 3; c++) { m->pos[v][c] = rdf(p + 4 * c); m->nrm[v][c] = rdf(p + 12 + 4 * c); }
        for (int c = 0; c < 2; c++) m->uv[v][c] = rdf(p + 24 + 4 * c);
        float s = 0;
        for (int k = 0; k < 4; k++) {
            m->jnt[v][k] = p[32 + k];
            m->wgt[v][k] = rdf(p + 36 + 4 * k);
            if (bad(m->wgt[v][k]) || m->wgt[v][k] < 0 || m->jnt[v][k] >= nodes) m->wgt[v][k] = 0;
            s += m->wgt[v][k];
        }
        for (int c = 0; c < 3; c++)
            if (bad(m->pos[v][c]) || bad(m->nrm[v][c]) || (c < 2 && bad(m->uv[v][c]))) { imp_free(m); snprintf(err, en, "vertex %u: bad numbers", v); return 0; }
        if (s <= 0) { m->jnt[v][0] = 1; m->wgt[v][0] = 1; m->wgt[v][1] = m->wgt[v][2] = m->wgt[v][3] = 0; }   /* (unweighted: the pelvis) */
    }
    for (uint32_t t = 0; t < nt; t++, p += 16) {   /* (one strip per triangle: imp_write_cvxm joins them) */
        int tex = (int)rd32(p + 12);
        for (int c = 0; c < 3; c++) {
            uint32_t i = rd32(p + 4 * c);
            if (i >= nv) { imp_free(m); snprintf(err, en, "triangle %u: vertex %u out of range", t, i); return 0; }
            m->idx[3 * t + c] = (int)i;
        }
        if (tex < -1 || tex >= (int)ntex) { imp_free(m); snprintf(err, en, "triangle %u: texture %d out of range", t, tex); return 0; }
        m->strip[t] = (ImpStrip){ (int)(3 * t), 3, tex, 1, 0 };
    }
    m->ns = (int)nt; m->nidx = (int)(3 * nt); m->nmesh = 1;
    for (uint32_t k = 0; k < ntex; k++) {
        if ((size_t)(p - d) + 8 > n) { imp_free(m); snprintf(err, en, "file cut short"); return 0; }
        uint32_t w = rd32(p), h = rd32(p + 4);
        if (w < 8 || h < 8 || w > 1024 || h > 1024 || (w & (w - 1)) || (h & (h - 1))) { imp_free(m); snprintf(err, en, "texture %u: %ux%u (powers of two, 8..1024)", k, w, h); return 0; }
        p += 8;
        if ((size_t)(p - d) + 4 * (size_t)w * h > n) { imp_free(m); snprintf(err, en, "file cut short"); return 0; }
        int len;
        unsigned char* t = imp_tim2_from_rgba(p, (int)w, (int)h, &len);
        if (!t) { imp_free(m); snprintf(err, en, "out of memory"); return 0; }
        m->tim2[k] = t; m->tim2_len[k] = len; m->ntex = (int)k + 1;
        p += 4 * (size_t)w * h;
    }
    return 1;
}

/* the name and the motions of a source file (its header only) */
static int custom_header(const char* src, char* name, int nn, int* female)
{
    unsigned char h[80];
    FILE* f = pc_fopen(src, "rb");
    int ok = f && fread(h, 1, sizeof(h), f) == sizeof(h) && rd32(h) == RXCS_MAGIC;
    if (f) fclose(f);
    if (!ok) return 0;
    int l = 0;
    while (l < 47 && l < nn - 1 && h[32 + l]) l++;
    memcpy(name, h + 32, (size_t)l);
    name[l] = 0;
    for (int i = 0; i < l; i++) if ((unsigned char)name[i] < 32 || name[i] == '|') name[i] = ' ';
    *female = rd32(h + 24) & 1;
    return 1;
}

int custom_convert(const char* src, const char* out, char* name, int nn, int* female, char* err, int en)
{
    size_t n = 0;
    unsigned char* d = SDL_LoadFile(src, &n);
    ImpModel* m = calloc(1, sizeof(ImpModel));
    int ok = 0;
    if (!d || !m) snprintf(err, en, "cannot read %s", src);
    else if (custom_read(d, n, m, name, nn, female, err, en)) {
        ok = imp_write_cvxm(m, out, 1.0f, CUSTOM_GINDEX, NULL, err, en);
        imp_free(m);
    }
    SDL_free(d);
    free(m);
    return ok;
}

/* <import dir>/custom/<id>.rxcs, in name order (a stable order: the lists keep an import's place) */
static int name_cmp(const void* a, const void* b) { return strcmp(*(char* const*)a, *(char* const*)b); }

int custom_scan(CustomModel* out, int max)
{
    char base[1100], dir[1200];
    int count = 0, n = 0;
    import_base_dir(base, sizeof(base));
    SDL_snprintf(dir, sizeof(dir), "%s/custom", base);
    char** names = SDL_GlobDirectory(dir, "*.rxcs", SDL_GLOB_CASEINSENSITIVE, &count);
    if (!names) return 0;
    qsort(names, (size_t)count, sizeof(char*), name_cmp);
    for (int i = 0; i < count && n < max; i++) {
        CustomModel* c = &out[n];
        char src[1400], id[64];
        size_t l = strlen(names[i]);
        if (strchr(names[i], '/') || l < 6 || l - 5 >= sizeof(c->id)) continue;
        memcpy(id, names[i], l - 5);
        id[l - 5] = 0;
        if (!import_id_ok(id)) { host_log("import: custom model %s: the name may only have letters, digits and '_'\n", names[i]); continue; }
        memset(c, 0, sizeof(*c));
        SDL_snprintf(c->id, sizeof(c->id), "%s", id);
        SDL_snprintf(src, sizeof(src), "%s/%s", dir, names[i]);
        SDL_snprintf(c->file, sizeof(c->file), "%s/%s/%s.cvxm", dir, id, id);
        SDL_PathInfo si, ci;
        char err[256] = "", sub[1300];
        char ver[1400], line[64] = "";
        SDL_snprintf(ver, sizeof(ver), "%s/%s/version.txt", dir, id);
        FILE* vf = pc_fopen(ver, "r");
        if (vf) { if (!fgets(line, sizeof(line), vf)) line[0] = 0; fclose(vf); }
        int fresh = SDL_GetPathInfo(src, &si) && SDL_GetPathInfo(c->file, &ci) && ci.modify_time >= si.modify_time &&
                    atoi(line) == CUSTOM_CONVERT_VERSION;   /* (a newer converter converts again: the rig fixes of version 2) */
        SDL_snprintf(sub, sizeof(sub), "%s/%s", dir, id);
        SDL_CreateDirectory(sub);
        if (fresh ? !custom_header(src, c->name, sizeof(c->name), &c->female)
                  : !custom_convert(src, c->file, c->name, sizeof(c->name), &c->female, err, sizeof(err))) {
            host_log("import: custom model %s: %s\n", names[i], fresh ? "unreadable" : err);
            continue;
        }
        if (!fresh) {
            host_log("import: custom model %s converted to %s\n", names[i], c->file);
            if ((vf = pc_fopen(ver, "w"))) { fprintf(vf, "%d\n", CUSTOM_CONVERT_VERSION); fclose(vf); }
        }
        if (!c->name[0]) SDL_snprintf(c->name, sizeof(c->name), "%s", id);
        n++;
    }
    SDL_free(names);
    return n;
}
