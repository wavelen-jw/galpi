"""Galpi's account boundary for the optional Onedit live-embed-v1 kit."""

import asyncio
import json
import logging
from pathlib import Path
import re
import secrets
from uuid import uuid4

import httpx
from starlette.exceptions import HTTPException
from starlette.responses import Response

from .backend.store import digest, now
from .onedit.policy import ms
from .team_link import COOKIE, Link
from .teams import document, member, original, require, save, source_row
from .web_access import identify, session_owner

# Keyed by the exact app + runtime inventory. No generic iframe switch.
RICH_APP = "07f286e93baa8fdd7d054dfb26e28f7d0866b66c35303184e11a8fa6d0e5e231"
DEV_229 = "c61ea95eb7ac0025f33290a2af72f79a4c7c6ffae22c977887b2218609b9201b"
DEV_227 = "b24e87b06f08efe68faf427d9f69310cc3d7264bdeded6f7b88c83be7378e1f2"
DEV_226 = "f1b13c0c24430d9b886ec00fc6b4f50c874a9f69b2c7ad6311fb3bd933c8359b"
DEV_221 = "86401fe1611a572e4be0c5b0d240fbd0df3eb3cd10835047125ce2ddb92cae81"
BURST_219 = "63f941da407f25d60530161ca88c047db77488d8c388e69e77762c1cfca2d7e4"
LIGHT_219 = "8ee40c8e3ab879fa2b319b50b7bfcb7b8984b8a576670a18519ec10da68173c7"
PEER_219 = "b50d94d6529be9115a40eb81ea315c808563bff8b7ce97b32bce2997e382ffed"
DEV_219 = "3486c7229e8be563cb72848e8d3f7f428f355cd33040a3a1ae25a0b7bf3b5b05"
BUILDS_219 = (DEV_219, PEER_219, LIGHT_219, BURST_219)
DEV_218 = "bd0982a1de307f15f5fa9fa83fdaa990f0e46d724b60442ca51491ff90c96e22"
DEV_217 = "73d6d132ce2c35f04c9aac9cb4a9c846196da1aec5f67e1d851c276b3e78e612"
DEV_210 = "9620bb9c55a7b7f47c785be1d11da6ff66fe07f44d62a601d312f39183ce4928"
DEV_209 = "dd0fe09b285e8605a09c10be31fe6894d9b098174c08387b400a4073ace4cba8"
DEV_207 = "3711090968af7a9f098d5b20a446a34876bcdaaab0fcb47c9304f1e35fd3baa5"
DEV_205 = "b5b3a9100a33c86be44c6431d8b220435020da9f0fcd15c7bd14d5642fcacec1"
DEV_204 = "0cb9e91de4b7f2d42a437d7b06d55749a17d538ec5ac29dfc3fcbba75afbcd1a"
PUBLIC_202 = "d6f99806dfde3ff95b55c0c1f1046f8e40e4d47c0b6db1a353b1bfe67a1b308b"
PUBLIC_200 = "a78a969a646c476c68d6f2ad756e9c424f8e9f4c82412caac1de36f82cbe6707"
DEV_201 = "665f7fce480449f31ff5789d8c4d94750e56e0eb50d7979c7f0f4ced6e375ec5"
PUBLIC_180 = "527b9aff07f64ab2f94dc3d6ff575553ef6fed5e9fc533df8a4e9c632454a0f9"
DEV_181 = "6513194eeb9f05b2944478eeb2f915085c07f1faff3e767c98a182e576bbf163"
KITS: dict[tuple[str, str], tuple[str, int]] = {
    (
        RICH_APP,
        "3b1f426cdf6bdd2abaa1cfe6eb169e3279fd518f56b9d571b3caef00d301e0fd",
    ): ("d8e9a12bf0262b6fd221a941329d4c0037350d8c9b451f31552893bad208f2a0", 3),
    (
        "915c567d9a22286d173df5ed25952c7a885e7261fb081155b11173a3aae914b3",
        "f34f337abefe46f4ca5fb26604dd7874b93cd0bb0838547f3bdc75ad6987f04e",
    ): ("d8e9a12bf0262b6fd221a941329d4c0037350d8c9b451f31552893bad208f2a0", 3),
    (
        "a1b22f39019847ede12830d64e9e3b328621738504ae3744a191a462cd98f5aa",
        "ed669a0bde040cdd3ddf6ac8e43b5269163ecad5cb88478731c5749a94b17963",
    ): ("d8e9a12bf0262b6fd221a941329d4c0037350d8c9b451f31552893bad208f2a0", 1),
    (PEER_219, "fba6964b0ed058d043767828710981b56c20d8e3e9d5f43b4932d005d5363a7a"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (LIGHT_219, "6d2a53440c838aa6cd237f5ad961d114b09e8ec334898bc9ed86caaded1158bd"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (DEV_229, "01a597dde4244e585fb8f278662950821051855577636eb005bc72a3c8b91224"): ("10535592905c3948077c3a9331e6b442a1f8c72a3a3fd495fdc65fda1b207899", 3),
    (DEV_227, "b30e63cb641d66ab855f0efefb1042c2ab119e75618a568c88b6a40e05c05f02"): ("10535592905c3948077c3a9331e6b442a1f8c72a3a3fd495fdc65fda1b207899", 3),
    (DEV_226, "4948e7d9e397fd0f05c28c106b313372ff55c593c408bdcf62b0cbcf03ded50e"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (DEV_221, "c953ed7aa60f40b947e8c260d32072851aec5310399f37b04895b13d7f9c4212"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (BURST_219, "9481c13dd16a6dc5ab6a3d91ae0aa30d5bd9c6073209d4725aa93cf7d4e38dd2"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (DEV_219, "66e6af9c15828b619bb59befc99ddcdf45c3dfee5c4d43f17ff7a17e5c6d2699"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (DEV_218, "692b58b29ff53f4bc3aa81405be16647277980a9e089d960e12b9190ce78354d"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (DEV_217, "2aeea6e6ef992e1ae7043ba4b9208d3ed91852fdd9b25b70dce18f59c0e14ce9"): ("af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745", 3),
    (DEV_210, "280d0dac8ad45de3bafd55053d8e410c73662734cddb9a2e446f061446aaf0e8"): ("ab54a6cfc1ff79d2550175865965e04e95de32645873b462e8890bcf56b67ae0", 3),
    (DEV_209, "54edeeced4aad180e11df4a6cf2b22266d517c6d5045041fa2d29dfc0f733416"): ("ab54a6cfc1ff79d2550175865965e04e95de32645873b462e8890bcf56b67ae0", 3),
    (
        DEV_207,
        "b690df6372c5a61a29d8d9b8a80ade7ef79bd973b964e06e22fa27e4618c3a38",
    ): ("0bc3beecb543df8a9784cd043a816ed874cdcee16fe044bca7a5884177f3959f", 3),
    (
        DEV_205,
        "22afa81aed5876632a95d85b15b58f1fd472bb4bff7e2a8411ea7d06e12113fa",
    ): ("8617fd2286bcf5beaaf6e8c06b7d335ec2e1733b7de1b9ee8840dd0b7e2a1eb3", 3),
    (
        DEV_204,
        "ec2da8ece5f65bf00071a94d8fdaa0e45435d448d2f69ef5d2302548249591f3",
    ): ("be8db75762133485752d8a7b4ba61dd2773b189e80ea30d7c13817df5f7794e7", 3),
    (
        PUBLIC_202,
        "28cfecf2fbc9b4d918552639ae49417a1398e919993d3db951aa9a7193657b59",
    ): ("be8db75762133485752d8a7b4ba61dd2773b189e80ea30d7c13817df5f7794e7", 3),
    (
        DEV_201,
        "18a7bb610e7e70a85ad907621f16ce5fb9dbda36d3ee92f665bd3066f76998e2",
    ): ("be8db75762133485752d8a7b4ba61dd2773b189e80ea30d7c13817df5f7794e7", 3),
    (
        PUBLIC_200,
        "cb6e48e21874602c1c59209828c01294464a6c5d8f15fb79ff423dd8173c5928",
    ): ("be8db75762133485752d8a7b4ba61dd2773b189e80ea30d7c13817df5f7794e7", 3),
    (
        DEV_181,
        "4a516fff0b2ac4c0cb51b0c8b227cef6ff22f4d6ac6330a0d3102b37c85afb2b",
    ): ("be8db75762133485752d8a7b4ba61dd2773b189e80ea30d7c13817df5f7794e7", 3),
    (
        PUBLIC_180,
        "59f87282a9c80edb1bb928ad165c0f827e2f6863d40d22e8e8e019fb1601bf40",
    ): ("be8db75762133485752d8a7b4ba61dd2773b189e80ea30d7c13817df5f7794e7", 3),
}
ROUTE = re.compile(r"/r/([0-9a-f]{36})/shared/(redeem|preview|apply|operation)")
SCHEMA = """
CREATE TABLE IF NOT EXISTS team_live_binding(
 room TEXT PRIMARY KEY, source TEXT NOT NULL, generation INTEGER NOT NULL, edition INTEGER NOT NULL,
 saved TEXT, revision INTEGER, head INTEGER, finishing TEXT);
CREATE TABLE IF NOT EXISTS team_live_approvals(
 operation TEXT PRIMARY KEY, room TEXT, seat TEXT, identity TEXT, sid TEXT, proposal TEXT,
 preview TEXT, source TEXT, generation INTEGER, edition INTEGER, outcome TEXT, revision INTEGER);
CREATE TRIGGER IF NOT EXISTS team_live_cleanup AFTER DELETE ON team_rooms BEGIN
 DELETE FROM team_live_binding WHERE room=old.room;
 DELETE FROM team_live_approvals WHERE room=old.room; END;
CREATE TABLE IF NOT EXISTS team_unconfirmed(
 seat TEXT PRIMARY KEY, edition INTEGER NOT NULL, operation TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS team_drop_unconfirmed AFTER DELETE ON team_seats BEGIN
 DELETE FROM team_unconfirmed WHERE seat=old.id; END;
CREATE TABLE IF NOT EXISTS team_panels(
 seat TEXT PRIMARY KEY, sid TEXT UNIQUE, login TEXT, expires INTEGER, edition INTEGER, generation INTEGER,
 turn TEXT, target TEXT, original TEXT, format TEXT, until INTEGER, proposal TEXT, preview TEXT,
 operation TEXT, approved INTEGER);
CREATE TRIGGER IF NOT EXISTS team_drop_panel AFTER DELETE ON team_seats BEGIN
 DELETE FROM team_panels WHERE seat=old.id; END;
"""
PANEL = """SELECT p.*,s.room,s.identity,r.owner_key,r.doc,r.base,d.team,m.role,m.account
 FROM team_panels p JOIN team_seats s ON s.id=p.seat
 JOIN team_rooms r ON r.room=s.room JOIN team_docs d ON d.id=r.doc
 JOIN team_members m ON m.grant_id=s.grant_id AND m.team=d.team
 WHERE m.joined=1 AND p.expires>? """
EDIT = ("owner", "edit")
# team_panels.approved used to be a boolean. Legacy 1 may already have
# reached Link, so never treat it as evidence that a write was not sent.
WAITING_FOR_APPLY, RELAYED, RETIRED, COMMITTED, REJECTED = 2, 3, 4, 5, 6
log = logging.getLogger(__name__)


def live_text(value, rich=False):
    if not isinstance(value, str) or "\r" in value:
        return False
    if not rich:
        return 0 < len(value) <= 1024 and "\n" not in value
    return (
        len(value) <= 4000
        and value.count("\n") < 64
        and all(line.strip() for line in value.split("\n"))
    )


def preview_key(proposal, rich):
    if not rich:
        return proposal["previewDigest"]
    layout = proposal.get("layout")
    require(isinstance(layout, dict), 409)
    pages = [layout.get(k) for k in ("beforePages", "afterPages")]
    require(all(type(n) is int and n > 0 for n in pages), 409)
    return digest(
        json.dumps([proposal["previewDigest"], *pages, proposal["expiresAt"]]).encode()
    )


def active(db, sid, account):
    # Constant PANEL query; session and account are bound.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    row = db.execute(
        PANEL + "AND p.sid=? AND m.account=?", (ms(), sid, account)
    ).fetchone()
    require(row and identify(db, row["login"]) == account, 403)
    return row


def position(state, room, sha, *, closed=False):
    require(state["room"] == room and state["source"] == sha, 409)
    require(state["closed"] is closed, 410)
    point = {
        k: state[k] for k in ("source", "generation", "edition", "revision", "head")
    }
    require(
        all(type(point[k]) is int and point[k] >= 0 for k in point if k != "source"),
        502,
    )
    return point


def identifier(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", value), 422
    )
    return value


class Panel(Link):
    embedded = True

    def __init__(self, site, state, inventory):
        pin = KITS.get((state["pin"]["app"], inventory))
        if not pin or Path("dist/onedit-live.sha256").read_text().strip() != pin[0]:
            raise ValueError("link_panel_kit_mismatch")
        app = state["pin"]["app"]
        versions = {DEV_181: "1.8.1", PUBLIC_200: "2.0.0", DEV_201: "2.0.1", PUBLIC_202: "2.0.2", DEV_204: "2.0.4", DEV_205: "2.0.5", DEV_207: "2.0.7", DEV_209: "2.0.9", DEV_210: "2.0.10", DEV_217: "2.0.17", DEV_218: "2.0.18", **dict.fromkeys(BUILDS_219, "2.0.19"), DEV_221: "2.0.21", DEV_226: "2.0.26", DEV_227: "2.0.27", DEV_229: "2.0.29"}
        self.rich = app in (RICH_APP, PUBLIC_180) or app in versions
        app_stamp = Path("dist/onedit-live.app")
        if (self.rich or app_stamp.exists()) and app_stamp.read_text().strip() != state[
            "pin"
        ]["app"]:
            raise ValueError("link_panel_app_mismatch")
        version = versions.get(app)
        self.extended = version is not None
        if (
            self.extended
            and json.loads(Path("dist/onedit.json").read_bytes()).get("version")
            != version
        ):
            raise ValueError("link_personal_editor_mismatch")
        self.host_open = app in (DEV_209, DEV_210, DEV_217, DEV_218, *BUILDS_219, DEV_221, DEV_226, DEV_227, DEV_229)
        self.phase = pin[1]
        super().__init__(site, state["port"], state["token"])
        if app in (DEV_205, DEV_207, DEV_209, DEV_210, DEV_217, DEV_218, *BUILDS_219, DEV_221, DEV_226, DEV_227, DEV_229):
            self.bundle_prefix = f"assets/{app}-"
        self.panel = {
            "origin": self.config.editor,
            "phase": self.phase,
            **({"hostOpen": True} if self.host_open else {}),
            "rich": self.rich,
            "extended": self.extended,
            **({"handoff": True} if app in (DEV_207, DEV_209, DEV_210, DEV_217, DEV_218, *BUILDS_219, DEV_221, DEV_226, DEV_227, DEV_229) else {}),
            **({"liveSync": True} if app in (DEV_205, DEV_207, DEV_209, DEV_210, DEV_217, DEV_218, *BUILDS_219, DEV_221, DEV_226, DEV_227, DEV_229) else {}),
        }
        with self.store.db() as db:
            db.executescript(SCHEMA)

    async def rpc(self, row, method, **data):
        return await self.post(
            "/r/" + row["room"] + "/shared/" + method,
            row["owner_key"],
            json.dumps(data).encode(),
            relay=False,
            **{"Content-Type": "application/json"},
        )

    async def revoke(self, row):
        try:
            await self.rpc(row, "revoke", userId=row["identity"])
        except (httpx.HTTPError, HTTPException, OSError):
            # A failed notification cannot reinstate any Galpi proxy or model access.
            return False
        return True

    async def resolve_receipt(self, row, operation, finalize):
        with self.store.db() as db:
            recorded = db.execute(
                """SELECT * FROM team_live_approvals WHERE room=? AND seat=?
                  AND identity=? AND edition=? AND generation=? AND operation=?""",
                (
                    row["room"],
                    row["seat"],
                    row["identity"],
                    row["edition"],
                    row["generation"],
                    operation,
                ),
            ).fetchone()
            require(recorded, 409)
            if recorded["outcome"]:
                return dict(status=recorded["outcome"], revision=recorded["revision"])
        args = dict(
            userId=row["identity"], operationId=operation, edition=row["edition"]
        )
        result = (await self.rpc(row, "lookup", **args)).json()
        if finalize and result.get("status") == "unknown":
            status = (await self.rpc(row, "status")).json()
            if not self.supports(status, "resolve-approval-v1"):
                return {"status": "unknown"}
            stamp = {
                k: recorded[k] for k in ("room", "source", "generation", "edition")
            }
            require(all(status.get(k) == v for k, v in stamp.items()), 409)
            with self.store.db() as db:
                require(active(db, row["sid"], row["account"])["role"] in EDIT, 403)
            result = (
                await self.rpc(
                    row,
                    "lookup",
                    **stamp,
                    userId=row["identity"],
                    operationId=operation,
                    finalize=True,
                )
            ).json()
        outcome = result.get("status")
        if outcome == "committed":
            require(type(result.get("revision")) is int, 502)
            self.finish_relay(row["seat"], operation, COMMITTED, result["revision"])
        elif outcome == "cancelled" and finalize:
            self.finish_relay(row["seat"], operation, RETIRED)
        else:
            return {"status": "unknown"}
        return result

    async def handoff(self, team, doc, user, login, sid, base):
        require(self.panel.get("handoff"), 409)

        def validate(db):
            row = active(db, sid, user)
            require(row["login"] == login and row["team"] == team and row["doc"] == doc, 403)
            require(document(db, team, doc)["head"] == base, 409)
            return row

        with self.store.db() as db:
            row = validate(db)
            sha = source_row(db, doc, row["base"])["hash"]
        state = position((await self.rpc(row, "status")).json(), row["room"], sha)
        with self.store.db() as db:
            fresh = validate(db)
            require(all(fresh[k] == row[k] for k in ("seat", "role", "room", "base")), 409)
            require(all(fresh[k] == state[k] for k in ("generation", "edition")), 409)
        return dict(room=row["room"], role="editor" if row["role"] in EDIT else "viewer",
                    version=base, original=row["base"] == base, **state)

    async def command(self, team, doc, user, login, action, data):
        try:
            sid = identifier(data["sessionId"])
            if action == "join":
                return await self.join(
                    team, doc, user, login, sid, identifier(data["base"])
                )
            if action == "checkpoint":
                if data.get("handoff") is True:
                    return await self.handoff(team, doc, user, login, sid, identifier(data["base"]))
                # Peers may observe only a completed Galpi save for this admission.
                with self.store.db() as db:
                    row = active(db, sid, user)
                    require(
                        row["login"] == login and row["team"] == team and row["doc"] == doc,
                        403,
                    )
                    saved = db.execute(
                        """SELECT v.source,v.number,b.head AS point,b.revision
                        FROM team_live_binding b JOIN team_versions v
                          ON v.source=b.saved AND v.room=b.room AND v.point=b.head
                        JOIN team_docs d ON d.id=v.doc AND d.head=v.source
                        WHERE d.id=? AND d.team=? AND b.room=? AND b.generation=? AND b.edition=?""",
                        (doc, team, row["room"], row["generation"], row["edition"]),
                    ).fetchone()
                    return dict(saved) if saved else {}
            if self.extended and action in ("reconcile", "lookup", "finalize"):
                with self.store.db() as db:
                    row = active(db, sid, user)
                    require(
                        row["login"] == login
                        and row["team"] == team
                        and row["doc"] == doc
                        and row["role"] in EDIT,
                        403,
                    )
                return await self.resolve_receipt(
                    row, identifier(data["operationId"]), action == "finalize"
                )
            require(action != "finalize", 409)
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = active(db, sid, user)
                require(
                    row["login"] == login and row["team"] == team and row["doc"] == doc,
                    403,
                )
                if action == "leave":
                    db.execute("DELETE FROM team_panels WHERE sid=?", (sid,))
                    db.execute(
                        "DELETE FROM team_connections WHERE seat=?", (row["seat"],)
                    )
                else:
                    require(self.phase >= 2 and row["role"] in EDIT, 403)
                    if action == "memo-pin":
                        from .onedit.memo_batch import bind
                        from .onedit.policy import ident, sha as memo_sha
                        require(not row["operation"] or row["approved"] in (0, RETIRED, COMMITTED, REJECTED), 409)
                        require(not db.execute("SELECT 1 FROM team_unconfirmed WHERE seat=?", (row["seat"],)).fetchone(), 409)
                        replacement = bind(db, "@account-" + user, sid, data)
                        snap = data["snapshot"]
                        db.execute("""UPDATE team_panels SET turn=?,target=?,original=?,format=?,until=?,
                            preview=NULL,proposal=NULL,operation=NULL,approved=0 WHERE sid=?""",
                            (data["turn"], ident(snap["targetId"]), memo_sha(snap["sourceSha256"]),
                             memo_sha(snap["formatDigest"]), snap["expiresAt"], sid))
                        return {"replacement": replacement}
                    if action == "review":
                        return self.review(db, row, data)
                    require(
                        row["operation"] and row["operation"] == data["operationId"],
                        409,
                    )
                    if action == "reconcile":
                        state = row["approved"]
                        log.warning("Live edit receipt check, relay state=%s", state)
                        if state in (WAITING_FOR_APPLY, RETIRED):
                            # BEGIN IMMEDIATE serializes this with the relay reservation.
                            # Even a late iframe request cannot use this approval.
                            db.execute(
                                """UPDATE team_panels SET approved=?,proposal=NULL,preview=NULL
                                   WHERE sid=?""",
                                (RETIRED, sid),
                            )
                            return {"status": "not_sent"}
                        if state in (COMMITTED, REJECTED):
                            return {
                                "status": "committed"
                                if state == COMMITTED
                                else "rejected"
                            }
                    if action == "approve":
                        require(
                            row["until"] > ms()
                            and not row["approved"]
                            and row["preview"] == data["previewDigest"],
                            409,
                        )
                        self.answer(db, row)
                        if self.extended:
                            sha = source_row(db, doc, row["base"])["hash"]
                            origin = self.bound(db, row["room"], dict(row, source=sha))
                            require(
                                not db.execute(
                                    "SELECT 1 FROM team_unconfirmed WHERE seat=?",
                                    (row["seat"],),
                                ).fetchone(),
                                409,
                            )
                            db.execute(
                                """INSERT INTO team_live_approvals VALUES(?,?,?,?,?,?,?,?,?,?,NULL,NULL)""",
                                (
                                    row["operation"],
                                    row["room"],
                                    row["seat"],
                                    row["identity"],
                                    sid,
                                    row["proposal"],
                                    row["preview"],
                                    origin["source"],
                                    row["generation"],
                                    row["edition"],
                                ),
                            )
                            db.execute(
                                "INSERT INTO team_unconfirmed VALUES(?,?,?)",
                                (row["seat"], row["edition"], row["operation"]),
                            )
                        db.execute(
                            "UPDATE team_panels SET approved=? WHERE sid=?",
                            (WAITING_FOR_APPLY, sid),
                        )
            if action == "leave":
                await self.revoke(row)
                return {}
            args = dict(userId=row["identity"], operationId=row["operation"])
            if action in ("lookup", "reconcile"):
                return (
                    await self.rpc(row, "lookup", **args, edition=row["edition"])
                ).json()
            try:
                approval = (
                    await self.rpc(
                        row,
                        "approve",
                        **args,
                        sessionId=sid,
                        proposalId=row["proposal"],
                        previewDigest=row["preview"],
                    )
                ).json()
            except HTTPException as exc:
                if self.extended and exc.status_code in (409, 410, 422):
                    self.finish_relay(row["seat"], row["operation"], REJECTED)
                raise
            with self.store.db() as db:
                require(active(db, sid, user)["operation"] == row["operation"], 409)
            return approval
        except (KeyError, TypeError, ValueError, UnicodeError):
            raise HTTPException(422, "invalid_panel_request") from None
        except (httpx.HTTPError, OSError):
            raise HTTPException(503, "link_offline") from None

    async def join(self, team, doc, user, login, sid, base):
        with self.store.db() as db:
            edit = member(db, team, user)["role"] in EDIT
        if edit:
            await self.start(team, doc, user, base)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(identify(db, login) == user, 403)
            m = member(db, team, user)
            require(document(db, team, doc)["head"] == base, 409)
            room = db.execute(
                "SELECT * FROM team_rooms WHERE doc=? AND room IS NOT NULL", (doc,)
            ).fetchone()
            require(room, 409)
            sha = source_row(db, doc, room["base"])["hash"]
            name = db.execute(
                "SELECT display_name FROM galpi_accounts WHERE workspace=?", (user,)
            ).fetchone()[0]
            alias = re.sub(r"[^\w .-]", "", name or "")[:14].strip() or "참여자"
            db.execute(
                "INSERT OR IGNORE INTO team_seats VALUES(?,?,?,?)",
                (
                    secrets.token_hex(18),
                    room["room"],
                    m["grant_id"],
                    secrets.token_hex(24),
                ),
            )
            seat = db.execute(
                "SELECT * FROM team_seats WHERE room=? AND grant_id=?",
                (room["room"], m["grant_id"]),
            ).fetchone()
            require(
                not db.execute(
                    "SELECT 1 FROM team_panels WHERE sid=?", (sid,)
                ).fetchone(),
                409,
            )
        status = (await self.rpc(room, "status")).json()
        state = position(status, room["room"], sha)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(
                db.execute(
                    "SELECT 1 FROM team_rooms WHERE doc=? AND room=?",
                    (doc, room["room"]),
                ).fetchone(),
                409,
            )
            db.execute(
                "INSERT OR IGNORE INTO team_live_binding(room,source,generation,edition) VALUES(?,?,?,?)",
                (room["room"], sha, state["generation"], state["edition"]),
            )
            checkpoint = self.bound(db, room["room"], state)
        # Recover only an operation receipt. A fresh admission never inherits a proposal.
        last = None
        with self.store.db() as db:
            previous = db.execute(
                "SELECT operation FROM team_unconfirmed WHERE seat=? AND edition=?",
                (seat["id"], state["edition"]),
            ).fetchone()
        if previous and m["role"] in EDIT:
            last = "unknown"
            try:
                lookup = await self.rpc(
                    room,
                    "lookup",
                    userId=seat["identity"],
                    operationId=previous[0],
                    edition=state["edition"],
                )
                if lookup.json().get("status") == "committed" and (
                    not self.extended or type(lookup.json().get("revision")) is int
                ):
                    last = "committed"
                    self.finish_relay(
                        seat["id"],
                        previous[0],
                        COMMITTED,
                        lookup.json().get("revision"),
                    )
            except (httpx.HTTPError, HTTPException, ValueError, OSError):
                pass
        role = "editor" if m["role"] in EDIT else "viewer"
        proof = (
            await self.rpc(
                room,
                "admit",
                userId=seat["identity"],
                documentId=doc,
                alias=alias,
                role=role,
                origin=self.config.host,
                sessionId=sid,
                source=sha,
                generation=state["generation"],
                edition=state["edition"],
                expiresAt=ms() + 3600000,
            )
        ).json()
        ticket = secrets.token_urlsafe(32)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(
                identify(db, login) == user
                and member(db, team, user)["grant_id"] == m["grant_id"]
                and db.execute(
                    "SELECT 1 FROM team_seats WHERE id=?", (seat["id"],)
                ).fetchone(),
                403,
            )
            if m["role"] in ("owner", "edit"):
                db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                           ("galpi.edit."+m["grant_id"]+"."+doc, str(ms())))
            db.execute(
                "DELETE FROM team_entries WHERE expires<=? OR seat=?",
                (now(), seat["id"]),
            )
            db.execute("DELETE FROM team_connections WHERE seat=?", (seat["id"],))
            db.execute(
                "DELETE FROM team_panels WHERE seat=? OR expires<=?", (seat["id"], ms())
            )
            db.execute(
                "INSERT INTO team_panels(seat,sid,login,expires,edition,generation) VALUES(?,?,?,?,?,?)",
                (
                    seat["id"],
                    sid,
                    login,
                    proof["expiresAt"],
                    state["edition"],
                    state["generation"],
                ),
            )
            db.execute(
                "INSERT INTO team_entries VALUES(?,?,?,?)",
                (
                    digest(ticket.encode()),
                    seat["id"],
                    login,
                    min(now() + 60, proof["joinUntil"] // 1000),
                ),
            )
        return dict(
            previousApply=last,
            previousOperation=previous[0]
            if self.extended and previous and last == "unknown"
            else None,
            canFinalize=self.supports(status, "resolve-approval-v1"),
            savedPoint=checkpoint["head"] if checkpoint["saved"] == base else None,
            savedRevision=checkpoint["revision"]
            if checkpoint["saved"] == base
            else None,
            ticket=ticket,
            role=role,
            room=room["room"],
            generation=room["reservation"],
            sessionProof=proof["sessionProof"],
            **{"edition": state["edition"], "linkGeneration": state["generation"]},
        )

    def finish_relay(self, seat, operation, state, revision=None):
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.extended:
                outcome = {
                    RETIRED: "cancelled",
                    COMMITTED: "committed",
                    REJECTED: "rejected",
                }[state]
                db.execute(
                    """UPDATE team_live_approvals SET outcome=?,revision=?
                    WHERE seat=? AND operation=? AND outcome IS NULL""",
                    (outcome, revision, seat, operation),
                )
            db.execute(
                """UPDATE team_panels SET approved=?
                   WHERE seat=? AND operation=? AND approved IN (?,?)""",
                (state, seat, operation, RELAYED, WAITING_FOR_APPLY),
            )
            db.execute(
                "DELETE FROM team_unconfirmed WHERE seat=? AND operation=?",
                (seat, operation),
            )

    async def operation(self, team, doc, user, base, action, session, generation):
        require(action != "join" and self.phase >= 3, 409)
        return await super().operation(
            team, doc, user, base, action, session, generation
        )

    @staticmethod
    def bound(db, room, point):
        row = db.execute(
            "SELECT * FROM team_live_binding WHERE room=?", (room,)
        ).fetchone()
        require(
            row
            and all(row[k] == point[k] for k in ("source", "generation", "edition")),
            409,
        )
        return row

    def supports(self, status, name):
        return (
            self.extended
            and isinstance(status.get("extensions"), list)
            and name in status["extensions"]
        )

    async def recovery(self, team, doc, user, d, state, sha, session, action):
        require(self.extended, 409)
        return await self.checkpoint(
            team, doc, user, d, state, sha, True, session, action
        )

    async def snapshot(self, team, doc, user, d, state, sha, end, session):
        return await self.checkpoint(team, doc, user, d, state, sha, end, session, None)

    async def checkpoint(self, team, doc, user, d, state, sha, end, session, action):
        room = state["room"]
        status = (await self.rpc(state, "status")).json()
        recovering = action == "recover"
        reason = status.get("reason")
        closed = status.get("closed") is True
        point = position(status, room, sha, closed=closed)
        head = point["head"]

        def check(db, expected):
            require(identify(db, session) == user, 403)
            member(db, team, user, ("owner",) if end else EDIT)
            require(
                document(db, team, doc)["head"] == expected
                and db.execute(
                    "SELECT 1 FROM team_rooms WHERE doc=? AND room=? AND reservation=?",
                    (doc, room, state["reservation"]),
                ).fetchone(),
                409,
            )
            return self.bound(db, room, point) if self.extended else None

        with self.store.db() as db:
            binding = check(db, d["head"])
            if binding and binding["revision"] is not None:
                require(point["revision"] >= binding["revision"], 409)
            stored = db.execute(
                "SELECT source FROM team_versions WHERE room=? AND point=? AND doc=?",
                (room, head, doc),
            ).fetchone()
        stamp = {"room": room, **point}
        if action:
            require(self.supports(status, "recover-final-v1"), 409)
            until = status.get("recoverUntil")
            expires = status.get("expiresAt")
            allowed = (
                closed
                and reason == "expired"
                and status.get("recoverable") is True
                and type(until) is int
                and type(expires) is int
                and expires <= ms() < until
            )
            # A lost finish reply can only close the matching, reread Galpi version.
            resumed = bool(
                closed
                and reason == "recovered"
                and binding
                and binding["finishing"] == "recover"
                and binding["head"] == head
                and binding["revision"] == point["revision"]
                and stored
                and stored[0] == binding["saved"] == d["head"]
            )
            if action == "status":
                return dict(
                    closed=closed,
                    expiresAt=expires,
                    recoverUntil=until,
                    recoverable=bool(allowed or resumed),
                    reason=reason,
                )
            require(allowed or resumed, 410)
            stamp["recover"] = True
        else:
            require(not closed, 410)
        sid = stored[0] if stored else d["head"]
        exported = None
        if (recovering and not resumed) or (not recovering and head and not stored):
            copy = await self.rpc(state, "export", **stamp)
            exported = digest(copy.content)
            expected = {"room": room, "original": 1, **point}
            require(
                all(copy.headers.get("x-" + k) == str(v) for k, v in expected.items())
                and copy.headers.get("content-type", "").split(";")[0]
                == "application/octet-stream"
                and copy.headers.get("content-length") == str(len(copy.content))
                and copy.headers.get("x-sha") == exported,
                502,
            )
            if not stored:
                sid = (
                    await asyncio.to_thread(
                        save,
                        self.store,
                        user,
                        team,
                        d["name"],
                        copy.content,
                        doc,
                        d["head"],
                        room=room,
                        point=head,
                        login=session,
                        recovery=recovering,
                    )
                )["source"]
        with self.store.db() as db:
            check(db, sid)
            saved = source_row(db, doc, sid)
            require(not exported or saved["hash"] == exported, 409)
        await asyncio.to_thread(original, self.store, saved)
        if self.extended and end:
            fresh = (await self.rpc(state, "status")).json()
            require(position(fresh, room, sha, closed=closed) == point, 409)
            if recovering:
                require(
                    self.supports(fresh, "recover-final-v1")
                    and fresh.get("reason") == reason
                    and (resumed or fresh.get("recoverable") is True),
                    409,
                )
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            check(db, sid)
            db.execute(
                "UPDATE team_live_binding SET saved=?,head=?,revision=?,finishing=? WHERE room=?",
                (sid, head, point["revision"], "recover" if recovering else None, room),
            )
        if end:
            require(
                (await self.rpc(state, "finish", **stamp)).json()["closed"] is True, 409
            )
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                check(db, sid)
                db.execute("DELETE FROM team_rooms WHERE doc=? AND room=?", (doc, room))
        return dict(
            source=sid, number=saved["number"], point=head, revision=point["revision"]
        )

    def access(self, req, room):
        browser = digest(req.cookies.get(COOKIE, "").encode())
        with self.store.db() as db:
            row = db.execute(
                """SELECT c.*,p.sid,r.doc,m.role,m.account,login.value AS login_value
                   FROM team_connections c JOIN team_panels p
                     ON c.seat=p.seat AND c.session=p.login
                   JOIN settings login ON login.name=c.session
                   JOIN team_seats s ON s.id=p.seat
                   JOIN team_rooms r ON r.room=s.room
                   JOIN team_docs d ON d.id=r.doc
                   JOIN team_members m ON m.grant_id=s.grant_id AND m.team=d.team
                   WHERE c.browser=? AND s.room=? AND p.expires>? AND m.joined=1""",
                (browser, room, ms()),
            ).fetchone()
            # One snapshot of membership, grant and login per frame. Never
            # reuse a decision across frames or retain the stored login value.
            require(row, 403)
            grant = dict(row, room=room)
            require(session_owner(grant.pop("login_value")) == grant["account"], 403)
            return grant

    async def http(self, req):
        path = req.url.path
        if path == "/link/open" or path == "/api/feature-usage":
            return await super().http(req)
        if path.startswith("/ai/live/") and req.method == "GET":
            key = path[len("/ai/live/") :]
            require((key or not req.url.query) and key != "index.html")
            return await self.asset(key or "index.html", panel=not key)
        match = ROUTE.fullmatch(path)
        if not match or req.method != "POST":
            raise HTTPException(404)
        room, method = match.groups()
        require(
            req.headers.get("origin") == self.config.editor
            and req.headers.get("x-onedit-room") == "1",
            403,
        )
        token = req.headers.get("authorization", "")
        require(token.startswith("Bearer ") and len(token) < 512, 403)
        length = int(req.headers.get("content-length", "-1"))
        require(0 < length <= 131072, 413)
        payload = await req.body()
        require(len(payload) == length, 400)
        data = json.loads(payload)
        require(isinstance(data, dict), 400)
        if method == "redeem" and str(data.get("sessionId", "")).startswith("guest-"):
            from .guest_edit import redeem
            return await redeem(self, room, path, token[7:], data, payload)
        grant = self.access(req, room)
        if method != "redeem":
            require(self.phase >= 2 and grant["role"] in EDIT, 403)
            require(grant["credential"] == digest(token[7:].encode()), 403)
        if method == "redeem":
            require(
                data.get("sessionId") == grant["sid"]
                and data.get("origin") == self.config.host
                and not grant["credential"],
                403,
            )
        if method in ("preview", "apply"):
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = active(db, grant["sid"], identify(db, grant["session"]))
                if method == "apply":
                    require(
                        row["approved"] == WAITING_FOR_APPLY
                        and row["operation"] == data.get("operationId")
                        and row["proposal"] == data.get("proposalId")
                        and row["until"] > ms(),
                        409,
                    )
                    self.answer(db, row)
                    db.execute(
                        "UPDATE team_panels SET approved=? WHERE sid=?",
                        (RELAYED, grant["sid"]),
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO team_unconfirmed VALUES(?,?,?)",
                        (row["seat"], row["edition"], row["operation"]),
                    )
                elif "discard" not in data:
                    require(
                        row["turn"]
                        and (not row["operation"] or row["approved"] == RETIRED)
                        and row["until"] > ms()
                        and isinstance(data.get("before"), str)
                        and digest(data["before"].encode()) == row["original"]
                        and data.get("after") == self.answer(db, row)
                        and data["after"] != data["before"]
                        and data["before"].count("\n") == data["after"].count("\n"),
                        409,
                    )
        try:
            response = await self.post(
                path,
                token[7:],
                payload,
                relay=True,
                **{"Content-Type": req.headers.get("content-type", "application/json")},
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            # No connection, hence no write. A read/write timeout is ambiguous.
            if method == "apply" and not self.extended:
                self.finish_relay(row["seat"], row["operation"], RETIRED)
            raise
        if method == "apply":
            if response.is_success:
                receipt = response.json()
                if isinstance(receipt, dict) and receipt.get("status") == "committed":
                    if not self.extended or type(receipt.get("revision")) is int:
                        self.finish_relay(
                            row["seat"],
                            row["operation"],
                            COMMITTED,
                            receipt.get("revision"),
                        )
            elif response.status_code in (400, 403, 409, 410, 422):
                self.finish_relay(row["seat"], row["operation"], REJECTED)
        require(self.access(req, room)["sid"] == grant["sid"], 403)
        if self.extended and response.is_success and method == "operation":
            receipt = response.json()
            if (
                receipt.get("status") == "committed"
                and type(receipt.get("revision")) is int
            ):
                with self.store.db() as db:
                    row = active(db, grant["sid"], identify(db, grant["session"]))
                    pending = db.execute(
                        "SELECT operation FROM team_unconfirmed WHERE seat=? AND edition=?",
                        (row["seat"], row["edition"]),
                    ).fetchone()
                if pending and pending["operation"] == data.get("operationId"):
                    self.finish_relay(
                        row["seat"],
                        pending["operation"],
                        COMMITTED,
                        receipt["revision"],
                    )
        if response.is_success and method == "preview":
            with self.store.db() as db:
                if "discard" in data:
                    db.execute(
                        "UPDATE team_panels SET preview=NULL,approved=0 WHERE sid=? AND proposal=?",
                        (grant["sid"], data["discard"]),
                    )
                else:
                    # Match the authenticated editor's receipt, not just the later host POST.
                    require(
                        db.execute(
                            """UPDATE team_panels SET proposal=?,preview=?,operation=NULL,approved=0
                           WHERE sid=? AND turn=? AND operation IS ? AND approved IS ?""",
                            (
                                data["proposalId"],
                                preview_key(data, self.rich),
                                grant["sid"],
                                row["turn"],
                                row["operation"],
                                row["approved"],
                            ),
                        ).rowcount,
                        409,
                    )
        if response.is_success and method == "redeem":
            h = response.headers
            require(
                h.get("x-ticket")
                and h.get("x-document") == grant["doc"]
                and h.get("x-role") == ("editor" if grant["role"] in EDIT else "viewer")
                and digest(response.content) == h.get("x-sha")
                and len(response.content) == int(h.get("content-length", "-1")),
                502,
            )
            with self.store.db() as db:
                require(
                    db.execute(
                        """UPDATE team_connections SET credential=?
                             WHERE browser=? AND seat=? AND credential IS NULL AND
                             EXISTS(SELECT 1 FROM team_panels WHERE seat=? AND sid=?)""",
                        (
                            digest(h["x-ticket"].encode()),
                            grant["browser"],
                            grant["seat"],
                            grant["seat"],
                            grant["sid"],
                        ),
                    ).rowcount,
                    403,
                )
        headers = {
            k: v
            for k, v in response.headers.items()
            if k == "content-type" or k.startswith("x-")
        }
        return Response(
            response.content, status_code=response.status_code, headers=headers
        )

    def for_model(self, db, owner, cid, rid, data):
        # Only a deliberately submitted selection enters the existing private edit flow.
        from .onedit.policy import ident, sha

        user = owner.removeprefix("@account-")
        sid = identifier(data.get("panel"))
        row = active(db, sid, user)
        require(
            self.phase >= 2
            and row["role"] in EDIT
            and data.get("transfer") is True
            and row["login"] == getattr(owner, "panel_login", None),
            403,
        )
        snap, text, context = (
            data.get("snapshot"),
            data.get("text"),
            data.get("adjacent", {}),
        )
        require(
            isinstance(snap, dict)
            and live_text(text, self.rich)
            and isinstance(context, dict)
            and set(context) <= {"before", "after"}
            and all(type(v) is str and len(v) <= 80 for v in context.values()),
            422,
        )
        require(
            type(snap.get("expiresAt")) is int
            and ms() < snap["expiresAt"] <= ms() + 300000
            and digest(text.encode()) == snap.get("sourceSha256"),
            409,
        )
        if data.get("mode") == "ask":
            # Read-only questions cannot bind an answer to an approval or replace a pending edit.
            def check_question(current):
                pin = active(current, sid, user)
                require(pin["role"] in EDIT and pin["login"] == row["login"]
                        and ms() < snap["expiresAt"], 409)

            return dict(
                mode="ask",
                data=dict(state="working_copy", selection=text, read_only_context=context),
                _check_selection=check_question,
            )

        db.execute(
            """UPDATE team_panels SET turn=?,target=?,original=?,format=?,until=?,
               preview=NULL,proposal=NULL,operation=NULL,approved=0 WHERE sid=?""",
            (
                rid,
                ident(snap.get("targetId")),
                sha(snap.get("sourceSha256")),
                sha(snap.get("formatDigest")),
                snap["expiresAt"],
                sid,
            ),
        )

        def check_selection(current):
            pin = active(current, sid, user)
            require(
                pin["turn"] == rid and pin["until"] > ms() and pin["role"] in EDIT, 409
            )

        return dict(
            mode="edit",
            data=dict(state="working_copy", selection=text, read_only_context=context),
            _check_selection=check_selection,
        )

    def answer(self, db, row):
        result = db.execute(
            """SELECT t.answer,t.receipts FROM turns t JOIN active_chats c ON c.head=t.id AND c.owner=t.owner
                   WHERE t.owner=? AND t.status='completed' AND t.id=? AND NOT EXISTS
                   (SELECT 1 FROM withheld w WHERE w.owner=t.owner AND w.turn=t.id)""",
            ("@account-" + row["account"], row["turn"]),
        ).fetchone()
        from .onedit.memo_batch import proposal
        require(result, 409)
        answer = proposal(result["answer"], result["receipts"], row["original"])
        require(live_text(answer, self.rich) and answer.strip(), 409)
        return answer

    def review(self, db, row, data):
        from .onedit.policy import ident, sha

        p = data["proposal"]
        require(
            row["turn"] == data["turn"]
            and row["until"] > ms()
            and not row["operation"]
            and p["proposalId"] == row["proposal"]
            and preview_key(p, self.rich) == row["preview"]
            and p["targetId"] == row["target"]
            and p["formatDigest"] == row["format"]
            and p["sourceSha256"] == row["original"]
            and type(p["before"]) is str
            and digest(p["before"].encode()) == row["original"]
            and p["after"] == self.answer(db, row)
            and type(p["expiresAt"]) is int
            and p["expiresAt"] > ms(),
            409,
        )
        op = str(uuid4())
        db.execute(
            """UPDATE team_panels SET proposal=?,preview=?,operation=?,until=min(until,?) WHERE sid=?""",
            (
                ident(p["proposalId"]),
                sha(p["previewDigest"]),
                op,
                p["expiresAt"],
                row["sid"],
            ),
        )
        return {"operationId": op}
