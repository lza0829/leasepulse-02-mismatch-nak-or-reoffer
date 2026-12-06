import React, { useEffect, useState } from "react";
import { api } from "../api";
import { formatResult } from "../format";

const CALIBER_NAK = "NAK";
const CALIBER_REGRANT = "改授";

export default function Solicit() {
  const [clients, setClients] = useState([]);
  const [offers, setOffers] = useState([]);
  const [cid, setCid] = useState(2);
  const [xid, setXid] = useState("xid-" + Date.now().toString().slice(-6));
  const [oid, setOid] = useState("");
  const [reqIp, setReqIp] = useState("");
  const [msg, setMsg] = useState("");
  const [caliber, setCaliber] = useState(CALIBER_NAK);
  const [caliberBusy, setCaliberBusy] = useState(false);

  const load = async () => {
    setClients(await api.clients());
    setOffers(await api.offers());
  };
  const loadCaliber = async () => {
    const r = await api.mismatchMode();
    if (r && r.口径) setCaliber(r.口径);
  };
  useEffect(() => {
    load().catch(console.error);
    loadCaliber().catch(console.error);
  }, []);

  const switchCaliber = async (mode) => {
    if (mode === caliber || caliberBusy) return;
    setCaliberBusy(true);
    try {
      const r = await api.setMismatchMode({ 口径: mode });
      setCaliber(r.口径 || mode);
      setMsg(
        mode === CALIBER_REGRANT
          ? "不符 Request 口径钮已拨到「改授新址」：错 IP 的 Request 将 Ack，授址簿/占用映绑定请求的新址。"
          : "不符 Request 口径钮已拨到「NAK 拒授」：错 IP 的 Request 将失败，拒授壁留痕，Offer 作废，不新增授址绑定。",
      );
    } catch (e) {
      setMsg("口径切换失败：" + (e.message || e));
    } finally {
      setCaliberBusy(false);
    }
  };

  const doDiscover = async () => {
    try {
      const r = await api.discover({ 客户端ID: cid, 事务号: xid });
      setMsg(formatResult(r));
      if (r.OfferID) setOid(String(r.OfferID));
      if (r.IP) setReqIp(r.IP);
    } catch (e) {
      setMsg("Discover 失败：" + (e.message || e));
    }
    await load();
  };

  const doRequest = async () => {
    if (!oid) {
      setMsg("请先抄/填 OfferID（先走完 Discover 或从下表复制 ID）。");
      return;
    }
    try {
      const r = await api.request({ OfferID: +oid, 请求IP: reqIp.trim() || null });
      setMsg(formatResult(r));
    } catch (e) {
      setMsg("Request 失败：" + (e.message || e));
    }
    await load();
  };

  return (
    <div className="page">
      <h1>索址单</h1>
      <p className="lead">Discover 出 Offer，再 Request 才能 Ack 进授址簿。只走到 Offer 会留在半协商。Request 所填 IP 与 Offer 不符时，按本页这枚「不符 Request 口径钮」收口——口径只在这里拨，脉钉板没有。</p>

      <div className="panel caliber-panel" data-testid="mismatch-caliber">
        <div className="caliber-head">
          <div>
            <div className="caliber-title">不符 Request 口径钮</div>
            <div className="caliber-sub">
              同一拍不符 Request 只许一种收口：NAK 拒授（拒授壁留痕、Offer 作废、不授址）或改授新址（绑定请求 IP、占用映同步）。
              选择即时写入后端并持久化，整页重进仍在；切客户端签再切回本页结论也不丢。
            </div>
          </div>
          <span className={`caliber-badge ${caliber === CALIBER_REGRANT ? "regrant" : "nak"}`} id="caliber-current">
            当前口径：{caliber === CALIBER_REGRANT ? "改授新址" : "NAK 拒授"}
          </span>
        </div>
        <div className="caliber-switch" role="radiogroup" aria-label="不符 Request 裁决口径">
          <button
            type="button"
            role="radio"
            aria-checked={caliber === CALIBER_NAK}
            data-caliber={CALIBER_NAK}
            className={`caliber-option nak ${caliber === CALIBER_NAK ? "active" : ""}`}
            disabled={caliberBusy}
            onClick={() => switchCaliber(CALIBER_NAK)}
          >
            <span className="co-name">NAK · 不符即拒授</span>
            <span className="co-desc">Request 失败 · 拒授壁留可检索记录 · Offer 作废 · 半协商失败 · 授址簿不新增绑定</span>
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={caliber === CALIBER_REGRANT}
            data-caliber={CALIBER_REGRANT}
            className={`caliber-option regrant ${caliber === CALIBER_REGRANT ? "active" : ""}`}
            disabled={caliberBusy}
            onClick={() => switchCaliber(CALIBER_REGRANT)}
          >
            <span className="co-name">改授 · 按请求 IP 新授</span>
            <span className="co-desc">Request 成功 Ack · 授址簿绑定 req-ip · 占用映占用 req-ip · 原 offer-ip 不占绑 · 拒授壁不新增拒授</span>
          </button>
        </div>
      </div>

      <div className="panel">
        <div className="row">
          <label>客户端ID
            <select value={cid} onChange={(e) => setCid(+e.target.value)}>
              {clients.map((c) => <option key={c.id} value={c.id}>{c.id} · {c.hostname}</option>)}
            </select>
          </label>
          <label>事务号<input value={xid} onChange={(e) => setXid(e.target.value)} /></label>
          <button onClick={doDiscover}>Discover</button>
        </div>
        <div className="row">
          <label>OfferID<input value={oid} onChange={(e) => setOid(e.target.value)} placeholder="从下表抄 Offer ID" /></label>
          <label>请求IP（可空=跟 Offer）<input value={reqIp} onChange={(e) => setReqIp(e.target.value)} placeholder="留空则 Ack 原 Offer IP" /></label>
          <button onClick={doRequest}>Request / Ack</button>
          <button className="secondary" onClick={load}>刷新</button>
          <span className={`caliber-inline ${caliber === CALIBER_REGRANT ? "regrant" : "nak"}`}>
            本拍口径：{caliber === CALIBER_REGRANT ? "改授新址（错 IP 也会授上）" : "NAK 拒授（错 IP 必驳回）"}
          </span>
        </div>
        {msg && <div className="msg" role="status">{msg}</div>}
      </div>
      <div className="panel">
        <table>
          <thead><tr><th>ID</th><th>客户端</th><th>池</th><th>Offer IP</th><th>XID</th><th>态</th><th>时间</th></tr></thead>
          <tbody>
            {offers.map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td><td>{r.client_id}</td><td>{r.pool_id}</td>
                <td className="ip-cell">{r.ip}</td><td>{r.xid}</td><td>{r.state}</td><td>{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
