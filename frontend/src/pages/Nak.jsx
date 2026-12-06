import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api";

export default function Nak() {
  const [rows, setRows] = useState([]);
  const [q, setQ] = useState("");
  const [msg, setMsg] = useState("");
  const load = async () => {
    const data = await api.naks();
    setRows(data);
    setMsg(`已刷新 · 共 ${data.length} 条拒授记录`);
  };
  useEffect(() => {
    api.naks().then(setRows).catch(console.error);
  }, []);
  const filtered = useMemo(() => {
    const kw = q.trim().toLowerCase();
    if (!kw) return rows;
    return rows.filter((r) =>
      [r.id, r.client_id, r.reason, r.at]
        .map((v) => String(v ?? "").toLowerCase())
        .some((s) => s.includes(kw)),
    );
  }, [rows, q]);
  return (
    <div className="page">
      <h1>拒授壁</h1>
      <p className="lead">池耗尽、止授、Request 与 Offer 不符等，都会在这里留下拒授迹。不符 Request 的 NAK 记录会带 OfferID、offer-ip 与 req-ip，可直接检索。</p>
      <div className="panel">
        <div className="row">
          <label className="nak-filter">检索（IP / OfferID / 客户端 / 原因）
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="例如 10.33.0.12 或 OfferID" />
          </label>
          <button className="secondary" onClick={load}>刷新拒授壁</button>
          {msg && <span className="caliber-inline nak">{msg}</span>}
        </div>
        <table>
          <thead><tr><th>ID</th><th>客户端</th><th>原因</th><th>时间</th></tr></thead>
          <tbody>{filtered.map((r) => <tr key={r.id}><td>{r.id}</td><td>{r.client_id}</td><td>{r.reason}</td><td>{r.at}</td></tr>)}</tbody>
        </table>
        {filtered.length === 0 && <div className="seam-empty" style={{ padding: 12 }}>没有匹配的拒授记录。</div>}
      </div>
    </div>
  );
}
