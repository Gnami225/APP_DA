"""Stockage des données : PostgreSQL (production), Google Sheet (ancienne base, puis copie de sauvegarde)
ou fichier Excel local (test / secours).

Les trois backends exposent la même interface :
    read(table) -> DataFrame
    append(table, rows: list[dict])
    update(table, key_col, key, values: dict)
"""
from __future__ import annotations

import threading
from pathlib import Path

import pandas as pd

from schema import TABLES


def _frame(rows: list[list], header: list[str], table: str) -> pd.DataFrame:
    cols = TABLES.get(table, header)
    df = pd.DataFrame(rows, columns=header) if rows else pd.DataFrame(columns=header)
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    df = df.fillna("")
    # lignes complètement vides (fréquentes en fin de feuille) écartées
    if len(df):
        plein = (df.astype(str).apply(lambda col: col.str.strip()) != "").any(axis=1)  # vectorisé (rapide)
        df = df.loc[plein]
    return df.reset_index(drop=True)


def _clean(v):
    """Valeur prête à écrire : nombres en nombres, le reste en texte."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return ""  # NaN / infini : case vide
    if isinstance(v, (int, float)):
        return v
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v)


def _fix_key(key: str) -> str:
    """Répare les erreurs de copie courantes de la clé privée."""
    key = str(key).strip().strip('"').strip("'")
    key = key.replace("\\n", "\n").replace("\r", "")
    head, tail = "-----BEGIN PRIVATE KEY-----", "-----END PRIVATE KEY-----"
    if head in key and tail in key:
        body = key.split(head, 1)[1].split(tail, 1)[0]
        body = "".join(body.split())  # retire espaces et retours parasites
        lines = [body[i:i + 64] for i in range(0, len(body), 64)]
        key = head + "\n" + "\n".join(lines) + "\n" + tail + "\n"
    return key


def _retry(fn, *args, **kwargs):
    """Rejoue l'appel si Google répond « trop de requêtes » (429) ou erreur passagère (5xx)."""
    import time
    from gspread.exceptions import APIError

    for attempt in range(6):
        try:
            return fn(*args, **kwargs)
        except APIError as exc:
            if getattr(exc, "code", 0) not in (429, 500, 502, 503) or attempt == 5:
                raise
            time.sleep(min(2 ** attempt, 30))


class GoogleSheetStore:
    """Backend Google Sheets via un compte de service. Une seule lecture groupée par rafraîchissement."""

    def __init__(self, service_account_info: dict, sheet_id: str):
        import gspread
        from google.oauth2.service_account import Credentials

        info = dict(service_account_info)
        info["private_key"] = _fix_key(info.get("private_key", ""))
        creds = Credentials.from_service_account_info(
            info,
            scopes=["https://www.googleapis.com/auth/spreadsheets"],
        )
        self.gc = gspread.authorize(creds)
        self.sh = _retry(self.gc.open_by_key, sheet_id)
        self._ws: dict = {ws.title: ws for ws in self.sh.worksheets()}  # pas d'appel : métadonnées déjà chargées
        self._headers: dict[str, list[str]] = {}
        self.ensure_schema()

    @staticmethod
    def _rng(table: str, rows: str = "") -> str:
        return f"'{table}'" + (f"!{rows}" if rows else "")

    def ensure_schema(self):
        import gspread

        for table, cols in TABLES.items():
            if table not in self._ws:
                ws = _retry(self.sh.add_worksheet, table, rows=1000, cols=max(len(cols), 10))
                _retry(ws.update, [cols], "A1")
                self._ws[table] = ws
        res = _retry(self.sh.values_batch_get, [self._rng(t, "1:1") for t in TABLES])
        for table, vr in zip(TABLES, res.get("valueRanges", [])):
            header = [str(h) for h in (vr.get("values") or [[]])[0]]
            missing = [c for c in TABLES[table] if c not in header]
            if missing:
                ws = self._ws[table]
                start = len(header) + 1
                need = start + len(missing) - 1
                if ws.col_count < need:
                    _retry(ws.add_cols, need - ws.col_count)
                _retry(ws.update, [missing], gspread.utils.rowcol_to_a1(1, start))
                header = header + missing
            self._headers[table] = header

    def read_all(self, tables=None) -> dict[str, pd.DataFrame]:
        """Lit les onglets demandés (tous par défaut) en UN seul appel Google."""
        tables = [t for t in (tables or TABLES) if t in TABLES]
        res = _retry(self.sh.values_batch_get, [self._rng(t) for t in tables],
                     params={"valueRenderOption": "UNFORMATTED_VALUE"})
        out = {}
        for table, vr in zip(tables, res.get("valueRanges", [])):
            values = vr.get("values") or []
            if not values:
                out[table] = _frame([], TABLES[table], table)
                continue
            header = [str(h) for h in values[0]]
            width = len(header)
            rows = [(list(r) + [""] * width)[:width] for r in values[1:]]
            out[table] = _frame(rows, header, table)
        return out

    def read(self, table: str) -> pd.DataFrame:
        return self.read_all([table])[table]  # un seul onglet (et non plus toute la base)

    def append(self, table: str, rows: list[dict]):
        if not rows:
            return
        from gspread.utils import InsertDataOption, ValueInputOption

        header = self._headers[table]
        data = [[_clean(r.get(c, "")) for c in header] for r in rows]
        _retry(self._ws[table].append_rows, data, value_input_option=ValueInputOption.raw,
               insert_data_option=InsertDataOption.insert_rows, table_range="A1")

    def update(self, table: str, key_col: str, key: str, values: dict):
        import gspread

        ws = self._ws[table]
        header = self._headers[table]
        keys = _retry(ws.col_values, header.index(key_col) + 1)
        try:
            row = [str(k) for k in keys].index(str(key)) + 1
        except ValueError as exc:
            raise KeyError(f"{key} introuvable dans {table}") from exc
        batch = []
        for col, val in values.items():
            a1 = gspread.utils.rowcol_to_a1(row, header.index(col) + 1)
            batch.append({"range": a1, "values": [[_clean(val)]]})
        _retry(ws.batch_update, batch)  # raw=True par défaut : valeurs écrites telles quelles

    def rewrite(self, table: str, df: pd.DataFrame):
        """Réécrit tout l'onglet avec les lignes de df (archivage annuel)."""
        header = self._headers[table]
        data = [header] + [[_clean(r.get(c, "")) for c in header] for r in df.to_dict("records")]
        ws = self._ws[table]
        _retry(ws.batch_clear, ["A2:ZZ"])
        _retry(ws.update, data, "A1", raw=True)

    def update_many(self, table: str, key_col: str, changes: dict[str, dict]):
        """Plusieurs lignes en 2 appels Google : lecture des clés, puis écriture groupée."""
        if not changes:
            return
        import gspread

        ws = self._ws[table]
        header = self._headers[table]
        keys = [str(k) for k in _retry(ws.col_values, header.index(key_col) + 1)]
        batch = []
        for key, values in changes.items():
            try:
                row = keys.index(str(key)) + 1
            except ValueError as exc:
                raise KeyError(f"{key} introuvable dans {table}") from exc
            for col, val in values.items():
                a1 = gspread.utils.rowcol_to_a1(row, header.index(col) + 1)
                batch.append({"range": a1, "values": [[_clean(val)]]})
        _retry(ws.batch_update, batch)


def _gs_ecrire_tout(self, donnees: dict[str, pd.DataFrame], entetes: dict[str, list[str]] | None = None):
    """Copie complète de plusieurs onglets en 3 appels Google (agrandissement, effacement, écriture) :
    sauvegarde de la base PostgreSQL dans le Google Sheet. Rien n'est écrit si un appel échoue avant."""
    import gspread

    entetes = entetes or {}
    tables = [t for t in donnees if t in self._ws]
    reqs, data = [], []
    for t in tables:
        header = list(dict.fromkeys(list(self._headers.get(t, [])) + list(entetes.get(t, [])) + TABLES.get(t, [])))
        df = donnees[t]
        lignes = [[_clean(r.get(c, "")) for c in header] for r in df.to_dict("records")]
        ws = self._ws[t]
        besoin_l, besoin_c = len(lignes) + 2, len(header)
        if ws.row_count < besoin_l or ws.col_count < besoin_c:
            reqs.append({"updateSheetProperties": {
                "properties": {"sheetId": ws.id, "gridProperties": {"rowCount": max(ws.row_count, besoin_l),
                                                                    "columnCount": max(ws.col_count, besoin_c)}},
                "fields": "gridProperties(rowCount,columnCount)"}})
        data.append({"range": self._rng(t, "A1"), "values": [header] + lignes})
        self._headers[t] = header
    if reqs:
        _retry(self.sh.batch_update, {"requests": reqs})
    _retry(self.sh.values_batch_clear, body={"ranges": [self._rng(t, "A2:ZZ") for t in tables]})
    import json
    paquet, taille = [], 0
    for d in data:  # envois d'environ 4 Mo (limite de taille des requêtes Google)
        n = len(json.dumps(d["values"], default=str))
        if paquet and taille + n > 4_000_000:
            _retry(self.sh.values_batch_update, {"valueInputOption": "RAW", "data": paquet})
            paquet, taille = [], 0
        paquet.append(d)
        taille += n
    if paquet:
        _retry(self.sh.values_batch_update, {"valueInputOption": "RAW", "data": paquet})
    self._ws = {ws.title: ws for ws in _retry(self.sh.worksheets)}  # tailles de grille à jour
    return len(tables)


GoogleSheetStore.ecrire_tout = _gs_ecrire_tout


class PostgresStore:
    """Backend PostgreSQL. Une table par onglet ; chaque ligne est gardée en JSONB, avec les mêmes valeurs que dans
    le Google Sheet (nombres en nombres, texte en texte) : le reste de l'application ne voit aucune différence.
    Des vues « v_<onglet> » à colonnes lisibles sont créées pour les requêtes SQL et les outils de BI."""

    def __init__(self, url: str):
        from psycopg_pool import ConnectionPool

        # prepare_threshold=None : compatible avec les poolers de connexions (PgBouncer / Supavisor)
        self.pool = ConnectionPool(url, min_size=1, max_size=8, open=True, timeout=30,
                                   kwargs={"prepare_threshold": None, "connect_timeout": 15},
                                   check=ConnectionPool.check_connection)
        self._headers: dict[str, list[str]] = {}
        self._index: set = set()
        self.actif = False
        self.ensure_schema()

    @staticmethod
    def _t(table: str):
        from psycopg import sql
        return sql.Identifier(table)

    # ---------------------------------------------------------------- schéma et métadonnées
    def ensure_schema(self):
        from psycopg import sql
        from psycopg.types.json import Jsonb

        with self.pool.connection() as cx, cx.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS _meta (cle text PRIMARY KEY, valeur jsonb, "
                        "maj timestamptz DEFAULT now())")
            cur.execute("SELECT cle, valeur FROM _meta")
            meta = dict(cur.fetchall())
            for table, cols in TABLES.items():
                cur.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} (_rid bigserial PRIMARY KEY, "
                                    "data jsonb NOT NULL DEFAULT '{{}}'::jsonb)").format(self._t(table)))
                header = list(meta.get("entete:" + table) or [])
                manque = [c for c in cols if c not in header]
                if manque or not header:
                    header = header + manque
                    cur.execute("INSERT INTO _meta (cle, valeur) VALUES (%s, %s) ON CONFLICT (cle) DO UPDATE "
                                "SET valeur = EXCLUDED.valeur, maj = now()", ("entete:" + table, Jsonb(header)))
                    self._vue(cur, table, header)
                self._headers[table] = header
            self.actif = bool(meta.get("base_active"))

    def _vue(self, cur, table: str, header: list[str]):
        """Vue lisible pour les requêtes SQL : une colonne texte par champ."""
        from psycopg import sql
        cols = sql.SQL(", ").join(sql.SQL("data->>{} AS {}").format(sql.Literal(c), sql.Identifier(c[:63]))
                                  for c in dict.fromkeys(header))
        cur.execute(sql.SQL("DROP VIEW IF EXISTS {}").format(sql.Identifier("v_" + table.lower())))
        cur.execute(sql.SQL("CREATE VIEW {} AS SELECT _rid, {} FROM {}").format(
            sql.Identifier("v_" + table.lower()), cols, self._t(table)))

    def meta(self, cle: str, defaut=None):
        with self.pool.connection() as cx:
            r = cx.execute("SELECT valeur FROM _meta WHERE cle = %s", (cle,)).fetchone()
        return defaut if r is None else r[0]

    def set_meta(self, cle: str, valeur):
        from psycopg.types.json import Jsonb
        with self.pool.connection() as cx:
            cx.execute("INSERT INTO _meta (cle, valeur) VALUES (%s, %s) ON CONFLICT (cle) DO UPDATE "
                       "SET valeur = EXCLUDED.valeur, maj = now()", (cle, Jsonb(valeur)))
        if cle == "base_active":
            self.actif = bool(valeur)

    def compter(self) -> dict[str, int]:
        from psycopg import sql
        q = sql.SQL(" UNION ALL ").join(sql.SQL("SELECT {}, count(*) FROM {}").format(sql.Literal(t), self._t(t))
                                        for t in TABLES)
        with self.pool.connection() as cx:
            return dict(cx.execute(q).fetchall())

    # ---------------------------------------------------------------- lecture
    def read_all(self, tables=None) -> dict[str, pd.DataFrame]:
        """Les onglets demandés en UNE requête (un seul aller-retour réseau)."""
        from psycopg import sql
        tables = [t for t in (tables or TABLES) if t in TABLES]
        if not tables:
            return {}
        q = sql.SQL(" UNION ALL ").join(
            sql.SQL("SELECT {}, COALESCE((SELECT json_agg(data ORDER BY _rid) FROM {}), '[]'::json)")
            .format(sql.Literal(t), self._t(t)) for t in tables)
        with self.pool.connection() as cx:
            res = dict(cx.execute(q).fetchall())
        out = {}
        for t in tables:
            lignes = res.get(t) or []
            header = list(self._headers.get(t) or TABLES[t])
            extra = {k for r in lignes for k in r} - set(header) if lignes else set()
            header += sorted(extra)
            rows = [[r.get(c, "") if r.get(c) is not None else "" for c in header] for r in lignes]
            out[t] = _frame(rows, header, t)
        return out

    def read(self, table: str) -> pd.DataFrame:
        return self.read_all([table])[table]

    # ---------------------------------------------------------------- écriture
    def _ligne(self, table: str, r: dict) -> dict:
        return {c: _clean(r.get(c, "")) for c in self._headers[table]}

    def _inserer(self, cur, table: str, rows: list[dict]):
        from psycopg import sql
        from psycopg.types.json import Jsonb
        with cur.copy(sql.SQL("COPY {} (data) FROM STDIN").format(self._t(table))) as cp:
            for r in rows:
                cp.write_row((Jsonb(self._ligne(table, r)),))

    def append(self, table: str, rows: list[dict]):
        if not rows:
            return
        with self.pool.connection() as cx, cx.cursor() as cur:
            self._inserer(cur, table, rows)

    def _indexer(self, cur, table: str, key_col: str):
        """Index sur la colonne clé (ID_DA, Code_Parc…) créé à la première mise à jour : recherche instantanée."""
        import hashlib
        from psycopg import sql
        if (table, key_col) in self._index:
            return
        nom = "ix_" + hashlib.md5(f"{table}.{key_col}".encode()).hexdigest()[:16]
        cur.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} ((data->>{}))").format(
            sql.Identifier(nom), self._t(table), sql.Literal(key_col)))
        self._index.add((table, key_col))

    def update(self, table: str, key_col: str, key: str, values: dict):
        self.update_many(table, key_col, {key: values})

    def update_many(self, table: str, key_col: str, changes: dict[str, dict]):
        """Toutes les lignes en une transaction : si une clé est introuvable, rien n'est écrit (KeyError)."""
        if not changes:
            return
        from psycopg import sql
        from psycopg.types.json import Jsonb
        q = sql.SQL("UPDATE {t} SET data = data || %s WHERE _rid = (SELECT _rid FROM {t} WHERE data->>{k} = %s "
                    "ORDER BY _rid LIMIT 1)").format(t=self._t(table), k=sql.Literal(key_col))
        with self.pool.connection() as cx:
            with cx.cursor() as cur:
                self._indexer(cur, table, key_col)
            with cx.transaction(), cx.cursor() as cur:
                for key, values in changes.items():
                    cur.execute(q, (Jsonb({c: _clean(v) for c, v in values.items()}), str(key)))
                    if cur.rowcount == 0:
                        raise KeyError(f"{key} introuvable dans {table}")

    def rewrite(self, table: str, df: pd.DataFrame):
        """Remplace toutes les lignes de la table (archivage annuel), en une transaction."""
        from psycopg import sql
        with self.pool.connection() as cx, cx.transaction(), cx.cursor() as cur:
            cur.execute(sql.SQL("DELETE FROM {}").format(self._t(table)))
            self._inserer(cur, table, df.to_dict("records"))

    def importer(self, donnees: dict[str, pd.DataFrame], entetes: dict[str, list[str]] | None = None):
        """Copie intégrale (migration depuis le Google Sheet) en UNE transaction : tout ou rien."""
        from psycopg import sql
        from psycopg.types.json import Jsonb
        entetes = entetes or {}
        with self.pool.connection() as cx, cx.transaction(), cx.cursor() as cur:
            for t, df in donnees.items():
                if t not in TABLES:
                    continue
                header = list(dict.fromkeys(list(entetes.get(t) or []) + list(df.columns) + TABLES[t]))
                self._headers[t] = header
                cur.execute("INSERT INTO _meta (cle, valeur) VALUES (%s, %s) ON CONFLICT (cle) DO UPDATE "
                            "SET valeur = EXCLUDED.valeur, maj = now()", ("entete:" + t, Jsonb(header)))
                self._vue(cur, t, header)
                cur.execute(sql.SQL("DELETE FROM {}").format(self._t(t)))
                self._inserer(cur, t, df.to_dict("records"))


class ExcelStore:
    """Backend fichier Excel local : tests, ou serveur sur un PC du bureau."""

    _lock = threading.Lock()

    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.exists():
            self._create()
        self.ensure_schema()

    def _create(self):
        from openpyxl import Workbook

        wb = Workbook()
        wb.remove(wb.active)
        for table, cols in TABLES.items():
            ws = wb.create_sheet(table)
            ws.append(cols)
        wb.save(self.path)

    def ensure_schema(self):
        from openpyxl import load_workbook

        with self._lock:
            wb = load_workbook(self.path)
            changed = False
            for table, cols in TABLES.items():
                if table not in wb.sheetnames:
                    wb.create_sheet(table).append(cols)
                    changed = True
                    continue
                ws = wb[table]
                header = [c.value for c in ws[1]]
                for c in cols:
                    if c not in header:
                        ws.cell(1, len(header) + 1, c)
                        header.append(c)
                        changed = True
            if changed:
                wb.save(self.path)

    def read(self, table: str) -> pd.DataFrame:
        from openpyxl import load_workbook

        with self._lock:
            wb = load_workbook(self.path, read_only=True, data_only=True)
            rows = [list(r) for r in wb[table].iter_rows(values_only=True)]
            wb.close()
        if not rows:
            return _frame([], TABLES[table], table)
        header = [str(h) for h in rows[0]]
        body = [[("" if v is None else v) for v in r] for r in rows[1:]]
        return _frame(body, header, table)

    def read_all(self, tables=None) -> dict[str, pd.DataFrame]:
        """Plusieurs onglets en une seule ouverture du fichier."""
        from openpyxl import load_workbook

        tables = [t for t in (tables or TABLES) if t in TABLES]
        with self._lock:
            wb = load_workbook(self.path, read_only=True, data_only=True)
            brut = {t: [list(r) for r in wb[t].iter_rows(values_only=True)] if t in wb.sheetnames else []
                    for t in tables}
            wb.close()
        out = {}
        for t, rows in brut.items():
            if not rows:
                out[t] = _frame([], TABLES[t], t)
                continue
            header = [str(h) for h in rows[0]]
            out[t] = _frame([[("" if v is None else v) for v in r] for r in rows[1:]], header, t)
        return out

    def append(self, table: str, rows: list[dict]):
        from openpyxl import load_workbook

        with self._lock:
            wb = load_workbook(self.path)
            ws = wb[table]
            header = [c.value for c in ws[1]]
            for r in rows:
                ws.append([_clean(r.get(c, "")) for c in header])
            wb.save(self.path)

    def update(self, table: str, key_col: str, key: str, values: dict):
        from openpyxl import load_workbook

        with self._lock:
            wb = load_workbook(self.path)
            ws = wb[table]
            header = [c.value for c in ws[1]]
            kidx = header.index(key_col) + 1
            for row in range(2, ws.max_row + 1):
                if str(ws.cell(row, kidx).value) == str(key):
                    for col, val in values.items():
                        ws.cell(row, header.index(col) + 1, _clean(val))
                    wb.save(self.path)
                    return
            raise KeyError(f"{key} introuvable dans {table}")

    def update_many(self, table: str, key_col: str, changes: dict[str, dict]):
        """Plusieurs lignes : le fichier est ouvert et enregistré une seule fois."""
        if not changes:
            return
        from openpyxl import load_workbook

        with self._lock:
            wb = load_workbook(self.path)
            ws = wb[table]
            header = [c.value for c in ws[1]]
            kidx = header.index(key_col) + 1
            lignes = {}
            for row in range(2, ws.max_row + 1):
                lignes.setdefault(str(ws.cell(row, kidx).value), row)  # première ligne de chaque clé
            manquante = None
            for key, values in changes.items():
                row = lignes.get(str(key))
                if row is None:
                    manquante = key
                    break
                for col, val in values.items():
                    ws.cell(row, header.index(col) + 1, _clean(val))
            wb.save(self.path)
            if manquante is not None:
                raise KeyError(f"{manquante} introuvable dans {table}")

    def rewrite(self, table: str, df: pd.DataFrame):
        from openpyxl import load_workbook
        with self._lock:
            wb = load_workbook(self.path)
            ws = wb[table]
            header = [c.value for c in ws[1]]
            ws.delete_rows(2, ws.max_row)
            for r in df.to_dict("records"):
                ws.append([_clean(r.get(c, "")) for c in header])
            wb.save(self.path)
