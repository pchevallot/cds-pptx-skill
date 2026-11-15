#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Comptoir des Signaux / Pascal Chevallot
# SPDX-License-Identifier: EUPL-1.2
"""Insère à l'identique un bloc de diapositives natives (présentation du cabinet) dans un PPTX.

Aucune IA, aucun redessin : le XML des diapositives du bloc est copié avec ses mises en page,
masques, thèmes et images. Seuls changent l'effectif de personnes formées et sa date, sur la
diapositive déclarée par le bloc. Les notes du présentateur viennent du JSON du bloc.

Le bloc (presentation-cabinet.pptx + presentation-cabinet.json) vit hors de la skill, dans
l'atelier : --bloc, sinon CDS_PRESENTATION_CABINET, sinon cds-visuels/presentation-cabinet
cherché en remontant depuis le dossier du PPTX d'entrée, puis depuis le dossier courant.

Usage :
  presentation-cabinet.py --entree deck.pptx --sortie deck2.pptx --formes 5080 --au 2026-11-20 [--apres 1] [--bloc dossier]
Sortie standard : JSON {"titres": [...], "rangs": [...], "diapositives": N}.
Codes : 0 succès, 2 argument ou bloc invalide, 3 assemblage impossible.
"""
import argparse
import copy
import datetime
import json
import os
import posixpath
import re
import sys
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as E

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RID = "{" + NS["r"] + "}id"
T_SLIDE = NS["r"] + "/slide"
T_NOTES = NS["r"] + "/notesSlide"
T_MASTER = NS["r"] + "/slideMaster"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
def blocs_connus(depart):
    """cds-visuels/presentation-cabinet cherché en remontant depuis `depart`
    (dossier du PPTX d'entrée), puis depuis le dossier courant."""
    vus = []
    for base in (Path(depart).resolve(), Path.cwd()):
        for d in [base, *base.parents]:
            c = d / "cds-visuels" / "presentation-cabinet"
            if c not in vus:
                vus.append(c)
    return vus


class Echec(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def xml(b):
    return E.fromstring(b)


def dump(e):
    return E.tostring(e, xml_declaration=True, encoding="UTF-8", standalone=True)


def relfile(p):
    p = PurePosixPath(p)
    return str(p.parent / "_rels" / (p.name + ".rels"))


def owner(p):
    p = PurePosixPath(p)
    return str(p.parent.parent / p.name[:-5])


def resolve(p, t):
    return posixpath.normpath(t.lstrip("/") if t.startswith("/") else posixpath.join(posixpath.dirname(p), t))


def est_masque(name):
    return name.startswith("ppt/slideMasters/") and name.endswith(".xml") and "/_rels/" not in name


def ordre_slides(parts):
    pres = xml(parts["ppt/presentation.xml"])
    rels = {r.get("Id"): r.get("Target") for r in xml(parts["ppt/_rels/presentation.xml.rels"])}
    return [resolve("ppt/presentation.xml", rels[s.get(RID)]) for s in pres.find("p:sldIdLst", NS)]


def notes_de(parts, slide):
    rp = relfile(slide)
    if rp not in parts:
        return None
    for r in xml(parts[rp]):
        if r.get("Type") == T_NOTES:
            return resolve(slide, r.get("Target"))
    return None


def trouver_bloc(option, depart="."):
    candidats = [option] if option else [os.environ.get("CDS_PRESENTATION_CABINET")] + blocs_connus(depart)
    for c in candidats:
        if c and (Path(c) / "presentation-cabinet.json").is_file() and (Path(c) / "presentation-cabinet.pptx").is_file():
            return Path(c)
    raise Echec(2, "Bloc de présentation introuvable : préciser --bloc ou CDS_PRESENTATION_CABINET "
                   "(dossier contenant presentation-cabinet.pptx et presentation-cabinet.json).")


def format_effectif(n):
    return f"{n:,}".replace(",", " ")


def format_date(iso):
    try:
        d = datetime.date.fromisoformat(iso)
    except ValueError:
        raise Echec(2, f"Date « {iso} » invalide : écrire AAAA-MM-JJ.")
    return d.strftime("%d/%m/%Y")


def inserer(base, bloc_dir, formes, au, apres=1):
    conf = json.loads((bloc_dir / "presentation-cabinet.json").read_text(encoding="utf-8"))
    with ZipFile(bloc_dir / "presentation-cabinet.pptx") as z:
        src = {n: z.read(n) for n in z.namelist()}
    if xml(base["ppt/presentation.xml"]).find("p:sldSz", NS).attrib != xml(src["ppt/presentation.xml"]).find("p:sldSz", NS).attrib:
        raise Echec(3, "Format de diapositive différent entre le deck et le bloc.")
    effectif, date = format_effectif(formes), format_date(au)
    valeurs = {"effectif": effectif, "date": date}

    b_order, imports = ordre_slides(base), ordre_slides(src)
    if len(imports) != len(conf["slides"]):
        raise Echec(2, f"Le bloc compte {len(imports)} diapositives, son JSON en décrit {len(conf['slides'])}.")
    if not 0 <= apres <= len(b_order):
        raise Echec(2, f"--apres {apres} hors du deck ({len(b_order)} diapositives).")
    final = [("b", s) for s in b_order[:apres]] + [("s", s) for s in imports] + [("b", s) for s in b_order[apres:]]

    ren_base, ren_src = {}, {}
    for k, (cote, part) in enumerate(final, 1):
        if cote == "b":
            ren_base[part] = f"ppt/slides/slide{k}.xml"
            n = notes_de(base, part)
            if n:
                ren_base[n] = f"ppt/notesSlides/notesSlide{k}.xml"
        else:
            ren_src[part] = f"ppt/slides/slide{k}.xml"
    rang = {ren_src[p]: k for k, (c, p) in enumerate(final, 1) if c == "s"}

    dest = {}
    for name, data in base.items():
        if name.endswith(".rels") and name != "_rels/.rels":
            own = owner(name)
            newown = ren_base.get(own, own)
            root = xml(data)
            for r in root:
                if r.get("TargetMode") == "External":
                    continue
                t = resolve(own, r.get("Target"))
                t = ren_base.get(t, t)
                r.set("Target", posixpath.relpath(t, posixpath.dirname(newown) or "."))
            dest[relfile(newown)] = dump(root)
        else:
            dest[ren_base.get(name, name)] = data

    types = xml(base["[Content_Types].xml"])
    for e in types:
        if e.tag.endswith("Override"):
            p = e.get("PartName").lstrip("/")
            e.set("PartName", "/" + ren_base.get(p, p))
    over = {e.get("PartName"): e for e in types if e.tag.endswith("Override")}
    defaults = {(e.get("Extension") or "").lower() for e in types if e.tag.endswith("Default")}
    src_types = xml(src["[Content_Types].xml"])
    src_over = {e.get("PartName").lstrip("/"): e.get("ContentType") for e in src_types if e.tag.endswith("Override")}
    for e in src_types:
        if e.tag.endswith("Default") and (e.get("Extension") or "").lower() not in defaults:
            types.append(copy.deepcopy(e))
            defaults.add((e.get("Extension") or "").lower())

    mapped, done = dict(ren_src), set()

    def import_part(part):
        if part not in mapped:
            p = PurePosixPath(part)
            nom = "cab_" + p.name
            while str(p.parent / nom) in dest:
                nom = "cab_" + nom
            mapped[part] = str(p.parent / nom)
        new = mapped[part]
        if part in done:
            return new
        done.add(part)
        dest[new] = src[part]
        ctype = src_over.get(part)
        if ctype and "/" + new not in over:
            e = E.SubElement(types, "{" + CT + "}Override")
            e.set("PartName", "/" + new)
            e.set("ContentType", ctype)
            over["/" + new] = e
        rp = relfile(part)
        if rp in src:
            rels = xml(src[rp])
            for r in list(rels):
                if r.get("Type") == T_NOTES:
                    rels.remove(r)
                    continue
                if r.get("TargetMode") == "External":
                    continue
                t = resolve(part, r.get("Target"))
                if r.get("Type") == T_SLIDE and t not in ren_src:
                    raise Echec(3, f"{part} pointe vers une diapositive hors du bloc : {t}")
                r.set("Target", posixpath.relpath(import_part(t), posixpath.dirname(new)))
            dest[relfile(new)] = dump(rels)
        return new

    for part in imports:
        import_part(part)

    # Effectif et date : remplacements exacts, un seul de chaque.
    eff = conf["effectif"]
    part = ren_src[imports[eff["diapositive"] - 1]]
    root = xml(dest[part])
    table = {eff["texte_effectif"]: effectif + " ", eff["texte_date"]: "Au " + date}
    vus = {k: 0 for k in table}
    for t in root.iter("{" + NS["a"] + "}t"):
        if t.text in table:
            vus[t.text] += 1
            t.text = table[t.text]
    if any(v != 1 for v in vus.values()):
        raise Echec(3, f"Effectif ou date introuvable une seule fois sur la diapositive {eff['diapositive']} du bloc : {vus}")
    dest[part] = dump(root)

    # Notes du présentateur, sur le modèle d'une page de notes du deck.
    modele = next((n for n in (notes_de(base, s) for s in b_order) if n), None)
    if modele is None:
        raise Echec(3, "Le deck n'a aucune page de notes à prendre pour modèle.")
    modele_rels = xml(base[relfile(modele)])
    titres = []
    for k, part in enumerate(imports):
        new, info = ren_src[part], conf["slides"][k]
        n = rang[new]
        titres.append(info["titre"].format(**valeurs))
        lignes = [x.format(**valeurs) for x in info["parole"]] + [f"[Régie : {g.format(**valeurs)}]" for g in info["gestes"]]
        note = xml(base[modele])
        body = note.xpath('//p:sp[p:nvSpPr/p:nvPr/p:ph[@type="body"]]/p:txBody', namespaces=NS)[0]
        for p in body.findall("a:p", NS):
            body.remove(p)
        for ligne in lignes:
            r = E.SubElement(E.SubElement(body, "{" + NS["a"] + "}p"), "{" + NS["a"] + "}r")
            E.SubElement(r, "{" + NS["a"] + "}t").text = ligne
        for t in note.xpath('//a:fld[@type="slidenum"]/a:t', namespaces=NS):
            t.text = str(n)
        npart = f"ppt/notesSlides/notesSlide{n}.xml"
        if npart in dest:
            raise Echec(3, f"Collision de notes : {npart}")
        dest[npart] = dump(note)
        nr = copy.deepcopy(modele_rels)
        for r in nr:
            if r.get("Type") == T_SLIDE:
                r.set("Target", f"../slides/slide{n}.xml")
        dest[relfile(npart)] = dump(nr)
        e = E.SubElement(types, "{" + CT + "}Override")
        e.set("PartName", "/" + npart)
        e.set("ContentType", CT_NOTES)
        rels = xml(dest[relfile(new)])
        e = E.SubElement(rels, "{" + REL + "}Relationship")
        e.set("Id", "rIdNotesCabinet")
        e.set("Type", T_NOTES)
        e.set("Target", f"../notesSlides/notesSlide{n}.xml")
        dest[relfile(new)] = dump(rels)

    # presentation.xml : ordre, identifiants, masques importés.
    pres = xml(dest["ppt/presentation.xml"])
    prels = xml(dest["ppt/_rels/presentation.xml.rels"])
    par_cible = {resolve("ppt/presentation.xml", r.get("Target")): r.get("Id") for r in prels if r.get("Type") == T_SLIDE}
    lst = pres.find("p:sldIdLst", NS)
    anciens = {s.get(RID): s.get("id") for s in lst}
    maxid = max(int(v) for v in anciens.values())
    for s in list(lst):
        lst.remove(s)
    for k, (cote, part) in enumerate(final, 1):
        e = E.SubElement(lst, "{" + NS["p"] + "}sldId")
        if cote == "b":
            rid = par_cible[f"ppt/slides/slide{k}.xml"]
            e.set("id", anciens[rid])
        else:
            rid = f"rIdCabinet{k}"
            r = E.SubElement(prels, "{" + REL + "}Relationship")
            r.set("Id", rid)
            r.set("Type", T_SLIDE)
            r.set("Target", f"slides/slide{k}.xml")
            maxid += 1
            e.set("id", str(maxid))
        e.set(RID, rid)

    masters = pres.find("p:sldMasterIdLst", NS)
    ids = [int(x.get("id")) for x in masters]
    for name, data in dest.items():
        if est_masque(name):
            ids += [int(x.get("id")) for x in xml(data).findall(".//p:sldLayoutId", NS)]
    prochain = max(ids) + 1
    for off, part in enumerate(sorted(p for p in done if est_masque(p)), 1):
        new = mapped[part]
        m = xml(dest[new])
        for x in m.findall(".//p:sldLayoutId", NS):
            x.set("id", str(prochain))
            prochain += 1
        dest[new] = dump(m)
        rid = f"rIdMasterCabinet{off}"
        r = E.SubElement(prels, "{" + REL + "}Relationship")
        r.set("Id", rid)
        r.set("Type", T_MASTER)
        r.set("Target", posixpath.relpath(new, "ppt"))
        e = E.SubElement(masters, "{" + NS["p"] + "}sldMasterId")
        e.set("id", str(prochain))
        prochain += 1
        e.set(RID, rid)
    declares = {resolve("ppt/presentation.xml", r.get("Target")) for r in prels if r.get("Type") == T_MASTER}
    if declares != {n for n in dest if est_masque(n)}:
        raise Echec(3, "Un masque n'est pas déclaré dans presentation.xml : PowerPoint refuserait le fichier.")
    dest["ppt/presentation.xml"] = dump(pres)
    dest["ppt/_rels/presentation.xml.rels"] = dump(prels)
    dest["[Content_Types].xml"] = dump(types)

    if "docProps/app.xml" in dest:
        app = dest["docProps/app.xml"].decode("utf-8")
        nb_notes = sum(1 for n in dest if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", n))
        app = re.sub(r"<Slides>\d+</Slides>", f"<Slides>{len(final)}</Slides>", app)
        app = re.sub(r"<Notes>\d+</Notes>", f"<Notes>{nb_notes}</Notes>", app)
        dest["docProps/app.xml"] = app.encode("utf-8")

    # Contrôles : liens internes résolus, diapositives du deck inchangées, bloc inchangé hors effectif.
    for name, data in dest.items():
        if name.endswith(".rels") and name != "_rels/.rels":
            own = owner(name)
            for r in xml(data):
                if r.get("TargetMode") != "External" and resolve(own, r.get("Target")) not in dest:
                    raise Echec(3, f"Lien interne cassé : {name} -> {r.get('Target')}")
    for cote, part in final:
        if cote == "b" and dest[ren_base[part]] != base[part]:
            raise Echec(3, f"Diapositive du deck modifiée : {part}")
    for k, part in enumerate(imports, 1):
        if k != eff["diapositive"] and dest[ren_src[part]] != src[part]:
            raise Echec(3, f"Diapositive du bloc modifiée : {part}")
    return dest, {"titres": titres, "rangs": sorted(rang.values()), "diapositives": len(final)}


def ecrire(dest, chemin):
    with ZipFile(chemin, "w", ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", dest["[Content_Types].xml"])
        for name, data in dest.items():
            if name != "[Content_Types].xml":
                z.writestr(name, data)


def main(argv):
    ap = argparse.ArgumentParser(description="Insère la présentation du cabinet dans un PPTX, à l'identique.")
    ap.add_argument("--entree", required=True)
    ap.add_argument("--sortie", required=True)
    ap.add_argument("--formes", type=int, required=True, help="nombre de personnes formées à date (demander à Pascal)")
    ap.add_argument("--au", required=True, help="date de l'effectif, AAAA-MM-JJ")
    ap.add_argument("--apres", type=int, default=1, help="rang de la diapositive après laquelle insérer (1 = couverture)")
    ap.add_argument("--bloc")
    a = ap.parse_args(argv)
    try:
        bloc = trouver_bloc(a.bloc, Path(a.entree).parent)
        with ZipFile(a.entree) as z:
            base = {n: z.read(n) for n in z.namelist()}
        dest, info = inserer(base, bloc, a.formes, a.au, a.apres)
        ecrire(dest, a.sortie)
    except Echec as e:
        print(str(e), file=sys.stderr)
        return e.code
    print(json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
