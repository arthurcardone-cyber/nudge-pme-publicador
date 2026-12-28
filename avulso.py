"""Publica UM post fora da agenda (avulso.json), na hora. Só roda à mão (workflow "avulso").
Não mexe em agenda.json nem em publicados.json, para não atrapalhar a rodada do dia."""
import json, os, sys, urllib.parse
import publicar as p

it = json.load(open(os.path.join(p.AQUI, "avulso.json"), encoding="utf-8"))
if open(os.path.join(p.AQUI, "ligado.txt"), encoding="utf-8").read().strip().lower() != "sim":
    sys.exit("robô desligado")
tk = p.token()
uid, nome = p.detecta(tk)
if nome != p.CONTA:
    sys.exit(f"PAROU: a chave é da conta @{nome}")
if "--story" in sys.argv:  # story: vídeo de até 60 s, sem legenda nem link (a API não permite figurinha)
    cid = p.req("POST", f"{p.API}/{uid}/media", {"media_type": "STORIES", "video_url": p.url(it["story"]), "access_token": tk})["id"]
    p.espera_pronto(cid, tk)
    mid = p.req("POST", f"{p.API}/{uid}/media_publish", {"creation_id": cid, "access_token": tk})["id"]
    print("story publicado:", mid)
    print("no ar:", p.req("GET", f"{p.API}/{uid}/stories?" + urllib.parse.urlencode({"fields": "id,permalink,timestamp", "access_token": tk})).get("data"))
    sys.exit(0)
ja = p.req("GET", f"{p.API}/{uid}/media?" + urllib.parse.urlencode({"fields": "id,caption,permalink", "limit": 50, "access_token": tk}))["data"]
for m in ja:
    if (m.get("caption") or "").strip()[:70] == it["legenda"].strip()[:70]:
        sys.exit(f"PAROU: já está publicado: {m['permalink']}")
mid = p.publica(it, uid, tk)
print("publicado:", mid, p.req("GET", f"{p.API}/{mid}?" + urllib.parse.urlencode({"fields": "permalink", "access_token": tk})).get("permalink"))
