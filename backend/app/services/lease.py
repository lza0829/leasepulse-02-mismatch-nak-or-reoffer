from __future__ import annotations
from app.db import db
from app.services.common import add_seconds, ip_from_pool, now, row, rows


# 不符 Request 的两种收口口径。口径真源只在 mismatch_rule 表，由索址单的口径钮改写；
# 脉钉板（种子策略页）不暴露这枚钮，止授/冲突探测等也不参与本裁决。
MISMATCH_NAK = "NAK"
MISMATCH_REGRANT = "改授"
MISMATCH_LABELS = {
    MISMATCH_NAK: "NAK 拒授",
    MISMATCH_REGRANT: "改授新址",
}


def log(conn, kind: str, detail: str) -> None:
    conn.execute("INSERT INTO events(kind, detail, at) VALUES (?,?,?)", (kind, detail, now()))


def policy(conn) -> dict:
    return row(conn.execute("SELECT * FROM policy WHERE id=1").fetchone())


def list_pools() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM pools ORDER BY id").fetchall())


def list_clients() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM clients ORDER BY id").fetchall())


def list_offers() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM offers ORDER BY id DESC").fetchall())


def list_leases() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM leases ORDER BY id DESC").fetchall())


def list_renewals() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM renewals ORDER BY id DESC").fetchall())


def list_naks() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM naks ORDER BY id DESC").fetchall())


def list_half() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM half_nego ORDER BY id DESC").fetchall())


def list_occupancy() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM occupancy ORDER BY ip").fetchall())


def list_events() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 80").fetchall())


def get_policy() -> dict:
    with db() as conn:
        return policy(conn)


def set_policy(fields: dict) -> dict:
    allowed = {"lease_sec", "t1_ratio", "t2_ratio", "early_renew", "sticky_ip", "conflict_probe", "stop_grant"}
    vals = {k: v for k, v in fields.items() if k in allowed}
    if not vals:
        raise ValueError("无有效字段")
    sets = ", ".join(f"{k}=?" for k in vals)
    with db() as conn:
        conn.execute(f"UPDATE policy SET {sets} WHERE id=1", tuple(vals.values()))
        log(conn, "脉钉", str(vals))
        return policy(conn)


# ---------------------------------------------------------------------------
# 不符 Request 口径
# ---------------------------------------------------------------------------

def get_mismatch_mode(conn) -> str:
    r = conn.execute("SELECT mode FROM mismatch_rule WHERE id=1").fetchone()
    if not r:
        return MISMATCH_NAK
    mode = r["mode"]
    return mode if mode in (MISMATCH_NAK, MISMATCH_REGRANT) else MISMATCH_NAK


def _caliber_payload(mode: str) -> dict:
    return {
        "结果": "完成",
        "口径": mode,
        "模式": mode,
        "标签": MISMATCH_LABELS[mode],
        "可选": [
            {"值": MISMATCH_NAK, "标签": MISMATCH_LABELS[MISMATCH_NAK]},
            {"值": MISMATCH_REGRANT, "标签": MISMATCH_LABELS[MISMATCH_REGRANT]},
        ],
    }


def get_mismatch_caliber() -> dict:
    with db() as conn:
        return _caliber_payload(get_mismatch_mode(conn))


def normalize_caliber(raw: str | None) -> str:
    if raw is None or not str(raw).strip():
        raise ValueError("缺少口径")
    s = str(raw).strip()
    low = s.lower()
    if s == MISMATCH_REGRANT or "改授" in s or "regrant" in low or "re-grant" in low or low == "new":
        return MISMATCH_REGRANT
    if s == MISMATCH_NAK or "nak" in low or "拒授" in s or "拒绝" in s:
        return MISMATCH_NAK
    raise ValueError(f"未知不符 Request 口径：{raw}")


def set_mismatch_caliber(raw: str | None) -> dict:
    mode = normalize_caliber(raw)
    with db() as conn:
        conn.execute(
            "INSERT INTO mismatch_rule(id, mode) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET mode = excluded.mode",
            (mode,),
        )
        log(conn, "口径", f"索址单不符Request口径钮拨为 {mode}（{MISMATCH_LABELS[mode]}）")
    return _caliber_payload(mode)


def _used_hosts(conn, pool_id: int) -> set[int]:
    used = set()
    for r in conn.execute(
        "SELECT ip FROM leases WHERE pool_id=? AND state IN ('绑定','续租中','将到期')",
        (pool_id,),
    ):
        used.add(int(r["ip"].rsplit(".", 1)[-1]))
    for r in conn.execute(
        "SELECT ip FROM offers WHERE pool_id=? AND state='待确认'",
        (pool_id,),
    ):
        used.add(int(r["ip"].rsplit(".", 1)[-1]))
    return used


def _pick_ip(conn, pool: dict, client: dict) -> str | None:
    pol = policy(conn)
    used = _used_hosts(conn, pool["id"])
    if pol.get("sticky_ip") == "是":
        last = row(
            conn.execute(
                "SELECT ip FROM leases WHERE client_id=? AND pool_id=? ORDER BY id DESC LIMIT 1",
                (client["id"], pool["id"]),
            ).fetchone()
        )
        if last:
            host = int(last["ip"].rsplit(".", 1)[-1])
            if host not in used and pool["start_host"] <= host <= pool["end_host"]:
                return last["ip"]
    for host in range(pool["start_host"], pool["end_host"] + 1):
        if host not in used:
            return ip_from_pool(pool["network"], host)
    return None


def discover(client_id: int, xid: str) -> dict:
    with db() as conn:
        pol = policy(conn)
        if pol.get("stop_grant") == "是":
            conn.execute(
                "INSERT INTO naks(client_id, reason, at) VALUES (?,?,?)",
                (client_id, "止授中拒 Discover", now()),
            )
            log(conn, "拒授", f"client={client_id} 止授")
            return {"结果": "拒授", "说明": "止授中"}
        client = row(conn.execute("SELECT * FROM clients WHERE id=?", (client_id,)).fetchone())
        if not client:
            raise ValueError("无此客户端")
        pool_id = client["preferred_pool_id"] or 1
        pool = row(conn.execute("SELECT * FROM pools WHERE id=?", (pool_id,)).fetchone())
        ip = _pick_ip(conn, pool, client)
        if not ip:
            conn.execute(
                "INSERT INTO naks(client_id, reason, at) VALUES (?,?,?)",
                (client_id, "池耗尽", now()),
            )
            log(conn, "拒授", f"池耗尽 client={client_id}")
            return {"结果": "拒授", "说明": "池耗尽"}
        if pol.get("conflict_probe") == "是":
            # demo: host ending with 9 treated as conflict
            if ip.endswith(".9"):
                alt = _pick_ip(conn, pool, client)
                # mark .9 used fictively by inserting a phantom occupancy without lease
                conn.execute(
                    "INSERT OR REPLACE INTO occupancy(ip, lease_id, client_mac, state, at) VALUES (?,?,?,?,?)",
                    (ip, None, "冲突探测", "冲突", now()),
                )
                used = _used_hosts(conn, pool["id"])
                used.add(int(ip.rsplit(".", 1)[-1]))
                ip = None
                for host in range(pool["start_host"], pool["end_host"] + 1):
                    if host not in used:
                        ip = ip_from_pool(pool["network"], host)
                        break
                if not ip:
                    return {"结果": "拒授", "说明": "冲突后无空闲"}
        cur = conn.execute(
            "INSERT INTO offers(client_id, pool_id, ip, xid, state, at) VALUES (?,?,?,?,?,?)",
            (client_id, pool["id"], ip, xid, "待确认", now()),
        )
        oid = cur.lastrowid
        conn.execute(
            "INSERT INTO half_nego(client_id, offer_id, stage, state, at) VALUES (?,?,?,?,?)",
            (client_id, oid, "已Offer待Request", "进行中", now()),
        )
        log(conn, "索址", f"Discover→Offer {ip} xid={xid}")
        return {"结果": "完成", "OfferID": oid, "IP": ip, "XID": xid}


def _parse_pool_host(pool: dict, ip: str) -> int | None:
    """请求 IP 必须落在 Offer 所属池的网段与主机号段内（不做跨池迁址）。"""
    parts = (ip or "").strip().split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return None
    if parts[:3] != str(pool["network"]).split("."):
        return None
    host = int(parts[3])
    if not (pool["start_host"] <= host <= pool["end_host"]):
        return None
    return host


def _assert_regrant_target_free(conn, off: dict, req_ip: str) -> None:
    pool = row(conn.execute("SELECT * FROM pools WHERE id=?", (off["pool_id"],)).fetchone())
    if _parse_pool_host(pool, req_ip) is None:
        raise ValueError(
            f"请求IP {req_ip} 不在 Offer#{off['id']} 所在池 {pool['network']}.{pool['start_host']}-{pool['end_host']} 段内，"
            "改授只在同池内进行，不跨池迁址"
        )
    if conn.execute(
        "SELECT 1 FROM leases WHERE ip=? AND state IN ('绑定','续租中','将到期')", (req_ip,)
    ).fetchone():
        raise ValueError(f"请求改授地址 {req_ip} 已在授址簿绑定，不能重复授址")
    if conn.execute(
        "SELECT 1 FROM occupancy WHERE ip=? AND state='占用'", (req_ip,)
    ).fetchone():
        raise ValueError(f"请求改授地址 {req_ip} 已在占用映标记占用")
    if conn.execute(
        "SELECT 1 FROM offers WHERE ip=? AND state='待确认' AND id<>?", (req_ip, off["id"])
    ).fetchone():
        raise ValueError(f"请求改授地址 {req_ip} 仍被另一张待确认 Offer 悬挂")


def _grant_offer(conn, off: dict, grant_ip: str, *, mismatched: bool) -> dict:
    """Ack 收口：写授址簿、占用映，Offer 转已Ack，半协商完成。grant_ip 即最终绑定地址。"""
    pol = policy(conn)
    lease_sec = int(pol["lease_sec"])
    t1 = int(lease_sec * float(pol["t1_ratio"]))
    t2 = int(lease_sec * float(pol["t2_ratio"]))
    t0 = now()
    cur = conn.execute(
        """INSERT INTO leases(client_id, pool_id, ip, state, bound_at, t1_at, t2_at, expire_at, xid)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            off["client_id"],
            off["pool_id"],
            grant_ip,
            "绑定",
            t0,
            add_seconds(t0, t1),
            add_seconds(t0, t2),
            add_seconds(t0, lease_sec),
            off["xid"],  # 继承本张 Offer 的事务号，不是复用别的 XID
        ),
    )
    lid = cur.lastrowid
    client = row(conn.execute("SELECT * FROM clients WHERE id=?", (off["client_id"],)).fetchone())
    conn.execute(
        "INSERT OR REPLACE INTO occupancy(ip, lease_id, client_mac, state, at) VALUES (?,?,?,?,?)",
        (grant_ip, lid, client["mac"], "占用", t0),
    )
    conn.execute("UPDATE offers SET state='已Ack' WHERE id=?", (off["id"],))
    conn.execute(
        "UPDATE half_nego SET state='完成' WHERE offer_id=? AND state='进行中'",
        (off["id"],),
    )
    if mismatched:
        log(
            conn,
            "授址",
            f"不符改授 Ack lease={lid} 绑定ip={grant_ip} offer={off['id']} 原offer_ip={off['ip']} xid={off['xid']}",
        )
    else:
        log(conn, "授址", f"Ack lease={lid} ip={grant_ip}")
    return {"结果": "完成", "租约ID": lid, "IP": grant_ip}


def _adjudicate_nak(conn, off: dict, req_ip: str, mode: str) -> dict:
    """口径=NAK：Request 失败，拒授壁留可检索记录，Offer 作废，半协商收失败，不写授址/占用。"""
    reason = (
        f"Request地址{req_ip}与Offer地址{off['ip']}不符"
        f"（OfferID={off['id']}，客户端={off['client_id']}，裁决口径={mode}）"
    )
    conn.execute(
        "INSERT INTO naks(client_id, reason, at) VALUES (?,?,?)",
        (off["client_id"], reason, now()),
    )
    conn.execute("UPDATE offers SET state='作废' WHERE id=?", (off["id"],))
    conn.execute(
        "UPDATE half_nego SET state='失败' WHERE offer_id=? AND state='进行中'",
        (off["id"],),
    )
    log(
        conn,
        "拒授",
        f"不符Request裁决=NAK offer={off['id']} client={off['client_id']} "
        f"offer_ip={off['ip']} req_ip={req_ip}（拒授壁已留痕，未授址）",
    )
    return {
        "结果": "拒授",
        "说明": (
            f"Request 失败（NAK）：请求 IP {req_ip} 与 Offer 给出的 {off['ip']} 不符；"
            f"当前口径为「NAK 拒授」，Offer#{off['id']} 已作废，半协商收失败，拒授壁已留下可检索记录，授址簿不新增绑定。"
        ),
        "OfferID": off["id"],
        "OfferIP": off["ip"],
        "请求IP": req_ip,
        "口径": mode,
    }


def _adjudicate_regrant(conn, off: dict, req_ip: str) -> dict:
    """口径=改授新址：Request 成功，授址簿/占用映绑定请求的 req-ip-mismatch，原 offer-ip 不留绑定。"""
    _assert_regrant_target_free(conn, off, req_ip)
    res = _grant_offer(conn, off, req_ip, mismatched=True)
    log(
        conn,
        "口径",
        f"不符Request裁决=改授新址 offer={off['id']} client={off['client_id']} "
        f"offer_ip={off['ip']} -> req_ip={req_ip} lease={res['租约ID']}（拒授壁不新增拒授）",
    )
    res.update(
        {
            "口径": MISMATCH_REGRANT,
            "OfferID": off["id"],
            "OfferIP": off["ip"],
            "请求IP": req_ip,
            "说明": (
                f"Request 成功（改授新址）：Offer#{off['id']} 原 offer-ip={off['ip']} 不绑定，"
                f"按请求的 req-ip={req_ip} 授址；授址簿绑定与占用映占用均为 {req_ip}，授占合缝。"
            ),
        }
    )
    return res


def request_ack(offer_id: int, requested_ip: str | None = None) -> dict:
    with db() as conn:
        pol = policy(conn)
        if pol.get("stop_grant") == "是":
            return {"结果": "拒授", "说明": "止授中"}
        off = row(conn.execute("SELECT * FROM offers WHERE id=?", (offer_id,)).fetchone())
        if not off or off["state"] != "待确认":
            raise ValueError("无有效 Offer")
        # 请求 IP 留空（或与 Offer 相同）= 跟 Offer 走，任何口径下都正常 Ack。
        req_ip = (requested_ip or "").strip() or off["ip"]
        if req_ip == off["ip"]:
            return _grant_offer(conn, off, off["ip"], mismatched=False)
        # 不符 Request：这一拍只按索址单口径钮的当前值收口，两种口径互斥、只落一种真源。
        mode = get_mismatch_mode(conn)
        if mode == MISMATCH_REGRANT:
            return _adjudicate_regrant(conn, off, req_ip)
        return _adjudicate_nak(conn, off, req_ip, mode)


def renew(lease_id: int, kind: str = "T1") -> dict:
    with db() as conn:
        pol = policy(conn)
        lease = row(conn.execute("SELECT * FROM leases WHERE id=?", (lease_id,)).fetchone())
        if not lease or lease["state"] in ("已回收",):
            raise ValueError("无有效租约")
        if pol.get("early_renew") == "否" and kind == "提前":
            conn.execute(
                "INSERT INTO renewals(lease_id, kind, result, detail, at) VALUES (?,?,?,?,?)",
                (lease_id, kind, "拒绝", "禁止提前续租", now()),
            )
            log(conn, "续租", f"拒提前 lease={lease_id}")
            return {"结果": "拒绝", "说明": "禁止提前续租"}
        if pol.get("stop_grant") == "是" and lease["state"] == "绑定":
            # stop_grant blocks new grants; renew of bound still allowed unless we say otherwise
            pass
        lease_sec = int(pol["lease_sec"])
        t1 = int(lease_sec * float(pol["t1_ratio"]))
        t2 = int(lease_sec * float(pol["t2_ratio"]))
        t0 = now()
        conn.execute(
            "UPDATE leases SET state='续租中', bound_at=?, t1_at=?, t2_at=?, expire_at=? WHERE id=?",
            (t0, add_seconds(t0, t1), add_seconds(t0, t2), add_seconds(t0, lease_sec), lease_id),
        )
        conn.execute(
            "UPDATE leases SET state='绑定' WHERE id=?",
            (lease_id,),
        )
        conn.execute(
            "INSERT INTO renewals(lease_id, kind, result, detail, at) VALUES (?,?,?,?,?)",
            (lease_id, kind, "成功", f"新到期 {add_seconds(t0, lease_sec)}", t0),
        )
        log(conn, "续租", f"lease={lease_id} kind={kind}")
        return {"结果": "完成", "租约ID": lease_id, "到期": add_seconds(t0, lease_sec)}


def expire_reclaim(lease_id: int) -> dict:
    with db() as conn:
        lease = row(conn.execute("SELECT * FROM leases WHERE id=?", (lease_id,)).fetchone())
        if not lease:
            raise ValueError("无此租约")
        conn.execute("UPDATE leases SET state='已回收' WHERE id=?", (lease_id,))
        conn.execute("DELETE FROM occupancy WHERE lease_id=?", (lease_id,))
        log(conn, "回收", f"lease={lease_id} ip={lease['ip']}")
        return {"结果": "完成", "IP": lease["ip"]}


def abandon_half(half_id: int) -> dict:
    with db() as conn:
        h = row(conn.execute("SELECT * FROM half_nego WHERE id=?", (half_id,)).fetchone())
        if not h or h["state"] != "进行中":
            raise ValueError("无进行中半协商")
        if h["offer_id"]:
            conn.execute("UPDATE offers SET state='作废' WHERE id=?", (h["offer_id"],))
        conn.execute("UPDATE half_nego SET state='已放弃' WHERE id=?", (half_id,))
        log(conn, "半协商", f"放弃 half={half_id}")
        return {"结果": "完成"}


def verify_snapshot() -> dict:
    with db() as conn:
        leases = rows(
            conn.execute(
                "SELECT id, ip, state, client_id FROM leases WHERE state IN ('绑定','续租中','将到期')"
            ).fetchall()
        )
        occ = rows(conn.execute("SELECT * FROM occupancy").fetchall())
        occ_ips = {o["ip"] for o in occ if o["state"] == "占用"}
        lease_ips = {l["ip"] for l in leases}
        return {
            "授址绑定数": len(leases),
            "占用数": len(occ_ips),
            "仅授址有": sorted(lease_ips - occ_ips),
            "仅占用有": sorted(occ_ips - lease_ips),
            "对齐": lease_ips == occ_ips,
        }
