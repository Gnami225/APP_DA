"""Règles métier : numérotation, création et validation des DA."""
from __future__ import annotations

import re
import uuid
from functools import lru_cache
from datetime import date, datetime

import pandas as pd


def as_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def is_true(v) -> bool:
    return as_text(v).upper() in {"TRUE", "VRAI", "1", "OUI", "YES"}


def to_date(v):
    """Accepte date, datetime, texte ISO ou JJ/MM/AAAA, ou numéro de série Sheets."""
    if v in ("", None):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)):  # numéro de série Google Sheets / Excel
        return _date_serie(float(v))
    return _date_texte(str(v))


@lru_cache(maxsize=50_000)
def _date_serie(x: float):
    return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=x)).date()


@lru_cache(maxsize=50_000)
def _date_texte(v: str):
    """Même conversion que to_date, gardée en mémoire : les mêmes dates reviennent à chaque affichage."""
    s = v.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s[:19] if "T" in s or " " in s else s, fmt).date()
        except ValueError:
            continue
    return None


def fmt_date(v) -> str:
    d = to_date(v)
    return d.strftime("%d/%m/%Y") if d else ""


def fmt_dh(v, sep: str = " à ") -> str:
    """Date et heure : « 07/12/2026 à 09h51 » si l'heure est connue, sinon la date seule."""
    if isinstance(v, (datetime, pd.Timestamp)):
        if pd.isna(v):
            return ""
        return f"{v:%d/%m/%Y}" + (f"{sep}{v:%Hh%M}" if (v.hour, v.minute, v.second) != (0, 0, 0) else "")
    s = as_text(v).strip()
    if len(s) >= 16 and s[10] in " T" and s[13] == ":":
        return f"{fmt_date(s[:10])}{sep}{s[11:13]}h{s[14:16]}"
    return fmt_date(s)


def next_numero(da: pd.DataFrame, chantier: str, annee: int) -> str:
    """DA-<CHANTIER>-<AAAA>-<NNNN>, séquence par chantier et par année."""
    prefix = f"DA-{chantier}-{annee}-"
    seqs = [0]
    for n in da.get("N° DA", pd.Series(dtype=str)).map(as_text):
        if n.startswith(prefix):
            m = re.search(r"(\d+)$", n)
            if m:
                seqs.append(int(m.group(1)))
    return f"{prefix}{max(seqs) + 1:04d}"


def lignes_da(da_row: dict, lignes: list[dict], premier: int = 1) -> list[dict]:
    """Lignes articles d'une DA (à la création ou ajoutées lors d'une modification)."""
    return [{
        "ID_Ligne": uuid.uuid4().hex[:10],
        "ID_DA": da_row["ID_DA"],
        "N° Ligne": i,
        "Code_Parc": l.get("Code_Parc", ""),
        "Code Article": l.get("Code Article", ""),
        "Désignation": l["Désignation"],
        "Référence": l.get("Référence", ""),
        "Colisage": l.get("Colisage", ""),
        "Quantité": float(l["Quantité"]),
        "Usage": l.get("Usage", ""),
        "DA_Numero": da_row["N° DA"],
        "DA_Date": as_text(da_row["Date DA"])[:10],
        "DA_Chantier": da_row["Chantier"],
        "DA_Service": da_row["Service Demandeur"],
        "Statut ligne": "À commander",
    } for i, l in enumerate(lignes, start=premier)]


def build_da(store, entete: dict, lignes: list[dict], user: dict, extra: dict | None = None) -> tuple[dict, list[dict]]:
    """Écrit une DA et ses lignes. Retourne (ligne DA, lignes articles) telles qu'archivées.
    `extra` : champs de circuit (statut de départ, visa du responsable de service)."""
    da_df = store.read("DA")
    d_da = entete["Date DA"]
    numero = next_numero(da_df, entete["Chantier"], d_da.year)
    id_da = uuid.uuid4().hex[:8]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    da_row = {
        "ID_DA": id_da,
        "N° DA": numero,
        "Date DA": d_da.isoformat(),
        "Chantier": entete["Chantier"],
        "Code DA": entete.get("Code DA", ""),
        "Service Demandeur": entete["Service Demandeur"],
        "Demandeur": entete["Demandeur"],
        "Email Demandeur": user.get("Email", ""),
        "Responsable": entete["Responsable"],
        "Priorité": entete.get("Priorité", "Normale"),
        "Date besoin": entete["Date besoin"].isoformat() if entete.get("Date besoin") else "",
        "Observations": entete.get("Observations", ""),
        "Signature Demandeur": "",
        "Statut": "Émise",
        "Validé par": "",
        "Date validation": "",
        "Motif rejet": "",
        "Créé le": now,
    }
    da_row.update(extra or {})
    rows = lignes_da(da_row, lignes)
    # lignes d'abord : l'en-tête n'apparaît qu'une fois ses articles écrits
    store.append("HISTORIQUE_ARTICLES", rows)
    store.append("DA", [da_row])
    return da_row, rows


def decide(store, id_da: str, statut: str, valideur: str, motif: str = ""):
    values = {"Statut": statut, "Validé par": valideur,
              "Date validation": date.today().isoformat()}
    if statut == "Rejetée":
        values["Motif rejet"] = motif
    store.update("DA", "ID_DA", id_da, values)


def send_email(cfg: dict, to: list[str], subject: str, body: str,
               pdf_bytes: bytes | None = None, pdf_name: str = "DA.pdf") -> bool:
    """Envoi SMTP facultatif (ex. Gmail + mot de passe d'application). False si non configuré."""
    to = [t for t in to if t and "@" in t]
    if not cfg or not cfg.get("host") or not to:
        return False
    import smtplib
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = cfg.get("sender", cfg.get("user"))
    msg["To"] = ", ".join(dict.fromkeys(to))
    msg["Subject"] = subject
    msg.set_content(body)
    if pdf_bytes:
        msg.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename=pdf_name)
    with smtplib.SMTP(cfg["host"], int(cfg.get("port", 587)), timeout=20) as s:
        s.starttls()
        s.login(cfg["user"], cfg["password"])
        s.send_message(msg)
    return True


# --------------------------------------------------------------------------- achats
def to_num(v) -> float:
    """Nombre tolérant : « 1 250 000 », « 12,5 », vide -> 0."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if v == v else 0.0  # NaN -> 0
    t = as_text(v).replace(" ", "").replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return float(t) if t else 0.0
    except ValueError:
        return 0.0


def fmt_montant(v, decimales: int = 0) -> str:
    """1250000 -> « 1 250 000 » (séparateur espace, format FCFA)."""
    f = to_num(v)
    s = f"{f:,.{decimales}f}".replace(",", " ").replace(".", ",")
    return s


def montant_ligne(qte, pu, remise_pct=0) -> float:
    return round(to_num(qte) * to_num(pu) * (1 - to_num(remise_pct) / 100), 2)


def tva_ligne(l: dict, taux_defaut: float = 0) -> float:
    """TVA d'une ligne : son propre taux (colonne « TVA % »), sinon le taux par défaut."""
    t = l.get("TVA %")
    taux = taux_defaut if t is None or as_text(t) == "" else to_num(t)
    return montant_ligne(l.get("Quantité"), l.get("Prix unitaire HT"), l.get("Remise %")) * taux / 100


def totaux(lignes: list[dict], taux_tva: float = 0, appliquer_tva: bool = True, remise_globale: float = 0) -> dict:
    """Totaux du BC ; la TVA est calculée ligne par ligne (taux propre à chaque article).
    remise_globale (%) : remise commerciale sur le total HT (après les remises des lignes) ; la TVA est calculée sur
    le HT net (chaque ligne réduite du même pourcentage). « Total HT » = HT net à payer."""
    brut = round(sum(montant_ligne(l.get("Quantité"), l.get("Prix unitaire HT"), l.get("Remise %")) for l in lignes))
    rg = min(max(to_num(remise_globale), 0.0), 100.0)
    remise = round(brut * rg / 100)
    ht = brut - remise
    tva = round(sum(tva_ligne(l, taux_tva) for l in lignes) * (1 - rg / 100)) if appliquer_tva else 0
    return {"Total HT brut": brut, "Remise globale %": rg, "Remise globale (F)": remise, "Total HT": ht,
            "Montant TVA": tva, "Total TTC": ht + tva}


def numero_bc(prefixe: str, numero: int) -> str:
    """Préfixe + numéro sur 6 chiffres : BC-005944."""
    return f"{prefixe}{int(numero):06d}"


def next_numero_tcp(tcp: pd.DataFrame, prefixe: str, annee: int) -> str:
    """TCP-<AAAA>-<NNNN>, séquence annuelle."""
    base = f"{prefixe}{annee}-"
    seqs = [0]
    for n in tcp.get("N° TCP", pd.Series(dtype=str)).map(as_text):
        if n.startswith(base):
            m = re.search(r"(\d+)$", n)
            if m:
                seqs.append(int(m.group(1)))
    return f"{base}{max(seqs) + 1:04d}"


def nouvel_id(n: int = 8) -> str:
    return uuid.uuid4().hex[:n]


def maintenant() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def num_bc(v) -> str:
    """Numéro de BC comparable entre sources : « BC 5357 », « 5357 », « BC-005357 » -> « BC-005357 » ; autre
    libellé (BC11 ZIMBABWE, CAISSE…) inchangé."""
    t = as_text(v).upper()
    m = re.fullmatch(r"(?:BC)?\s*-?\s*0*(\d{3,6})", t)
    return f"BC-{int(m.group(1)):06d}" if m else t


def trace_validation(user: dict) -> dict:
    """Heure exacte et qualité du validateur (DA et BC) : le PDF affiche le cachet en gras « Validé par la Direction
    générale » seulement quand un membre de la Direction (rôle Direction) valide ; un administrateur valide comme
    avant."""
    qualite = ""
    if user.get("Rôle") == "Direction":
        qualite = as_text(user.get("Poste")) or "Direction générale"
    return {"Validé le": maintenant(), "Validé en tant que": qualite}


def version_tables(ctx, *tables: str):
    """Clé de cache d'un calcul : version des seules tables qu'il lit (il n'est refait que si elles changent)."""
    try:
        return ctx.version(*tables)
    except TypeError:  # contexte sans versions par table (tests) : version globale
        return ctx.version()
