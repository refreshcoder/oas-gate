import json, time
from engine.store import append_event, DB
import sqlite3

def seed():
    # wipe
    con=sqlite3.connect(DB); con.execute("DELETE FROM events"); con.commit(); con.close()
    seqs={"datengu":0,"xiaoA":0,"xiaoB":0}
    def emit(acc, typ, data, **kw):
        seqs[acc]+=1
        evt={"v":1,"seq":seqs[acc],"ts":time.strftime("%Y-%m-%dT%H:%M:%S+08:00",time.localtime()),
             "acc":acc,"run":kw.get("run","r-8f21"),"type":typ,"span":kw.get("span","sp-1"),
             "parent":kw.get("parent"),"data":data}
        append_event(acc, evt)
        return evt
    # datengu history
    emit("datengu","run.started",{"trigger":"schedule","rule":"Filter"})
    emit("datengu","state.changed",{"from":"IDLE","to":"PREPARING","by":"scheduler","reason":"到达计划时间 13:00"})
    emit("datengu","state.changed",{"from":"PREPARING","to":"RUNNING","by":"engine","reason":"模拟器就绪"})
    emit("datengu","task.started",{"task":"Orochi","plan_next_run":"2026-11-13T13:00:00"})
    emit("datengu","task.step",{"step":"Round 37 / 50 战斗结算","progress":0.62,"eta_s":120})
    emit("datengu","log",{"level":"info","text":"Round 37 / 50 战斗结算完成","file":"orochi.py","line":188})
    # xiaoB error
    emit("xiaoB","state.changed",{"from":"RUNNING","to":"NEEDS_HUMAN","by":"engine","reason":"模拟器未响应"})
    emit("xiaoB","error",{"code":"EMULATOR_UNREACHABLE","hint":"连续 3 次重连失败（最后响应 13:12:40）","actions":["reconnect","skip","view_screenshot"],"retryable":True})
    # xiaoA queued
    emit("xiaoA","state.changed",{"from":"PREPARING","to":"QUEUED","by":"engine","reason":"执行权被 大天狗 持有"})
    print("seeded", seqs)

if __name__=="__main__":
    seed()
