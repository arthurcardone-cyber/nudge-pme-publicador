"""Robô de publicação da @nudgepme_ia (Instagram API com login do Instagram).

Roda no GitHub Actions a cada 20 minutos. Para cada item de agenda.json cujo horário já chegou
(e que não está em publicados.json), cria o conteúdo no Instagram e publica.

Tipos:
  imagem     1 JPEG no grid
  carrossel  2 a 10 JPEGs no grid
  reel       1 vídeo; "grid": true mostra no grid (com "capa"), false só na aba de reels

Segredos (GitHub > Settings > Secrets):
  IG_TOKEN      token de acesso gerado no painel da Meta (só na primeira vez)
  IG_TOKEN_KEY  senha que cifra o token renovado em token.enc
Uso local:
  python publicar.py --conferir    mostra o que está agendado e testa se os arquivos estão no ar (não publica)
"""
import json, os, subprocess, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

import facebook

API = "https://graph.instagram.com/v23.0"   # trocado em detecta() se a chave for do tipo Facebook
IG_USER_ID = os.environ.get("IG_USER_ID", "17841439867500484")
CONTA = "nudgepme_ia"  # trava: não publica em nenhuma outra conta
TIPO = "instagram"
BASE = os.environ.get("MIDIA_BASE", "https://arthurcardone-cyber.github.io/nudge-pme-publicador/")
AQUI = os.path.dirname(os.path.abspath(__file__))
ESPERA_MAX = timedelta(hours=5, minutes=15)  # o GitHub só roda a cada 4 a 7 h: a rodada fica esperando o próximo horário
ATRASO_MAX = timedelta(hours=12)  # não publica nada que passou do horário há mais de 12 h (evita enxurrada)


def req(metodo, url, dados=None):
    corpo = urllib.parse.urlencode(dados).encode() if dados else None
    r = urllib.request.Request(url, data=corpo, method=metodo)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{metodo} {url.split('?')[0]} -> {e.code}: {e.read().decode(errors='ignore')[:500]}")


def token():
    chave = os.environ.get("IG_TOKEN_KEY")
    enc = os.path.join(AQUI, "token.enc")
    if chave and os.path.exists(enc):
        return subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", enc, "-pass", "env:IG_TOKEN_KEY"],
                              capture_output=True, text=True, check=True).stdout.strip()
    return os.environ["IG_TOKEN"]


def renovar(tk):
    """O token dura 60 dias; renova e guarda cifrado em token.enc (o workflow faz o commit)."""
    novo = req("GET", "https://graph.instagram.com/refresh_access_token?" +
               urllib.parse.urlencode({"grant_type": "ig_refresh_token", "access_token": tk}))["access_token"]
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-out", os.path.join(AQUI, "token.enc"),
                    "-pass", "env:IG_TOKEN_KEY"], input=novo, text=True, check=True)
    print("token renovado")


def espera_pronto(cid, tk, limite=600):
    t0 = time.time()
    while time.time() - t0 < limite:
        st = req("GET", f"{API}/{cid}?" + urllib.parse.urlencode({"fields": "status_code,status", "access_token": tk}))
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"container {cid}: {st}")
        time.sleep(10)
    raise RuntimeError(f"container {cid} não ficou pronto em {limite}s")


def url(arq):
    return BASE + urllib.parse.quote(arq)


def publica(item, uid, tk):
    tipo, leg = item["tipo"], item["legenda"]
    if tipo == "imagem":
        cid = req("POST", f"{API}/{uid}/media", {"image_url": url(item["arquivos"][0]), "caption": leg, "access_token": tk})["id"]
    elif tipo == "carrossel":
        filhos = [req("POST", f"{API}/{uid}/media", {"image_url": url(a), "is_carousel_item": "true", "access_token": tk})["id"]
                  for a in item["arquivos"]]
        for f in filhos:
            espera_pronto(f, tk)
        cid = req("POST", f"{API}/{uid}/media", {"media_type": "CAROUSEL", "children": ",".join(filhos),
                                                 "caption": leg, "access_token": tk})["id"]
    elif tipo == "reel":
        d = {"media_type": "REELS", "video_url": url(item["arquivos"][0]), "caption": leg,
             "share_to_feed": "true" if item.get("grid") else "false", "access_token": tk}
        if item.get("capa"):
            d["cover_url"] = url(item["capa"])
        cid = req("POST", f"{API}/{uid}/media", d)["id"]
    else:
        raise ValueError(tipo)
    espera_pronto(cid, tk)
    # às vezes o Instagram diz "pronto" e ainda recusa por alguns segundos (erro 2207027: nada foi publicado); aí espera e tenta de novo
    for tentativa in range(8):
        try:
            return req("POST", f"{API}/{uid}/media_publish", {"creation_id": cid, "access_token": tk})["id"]
        except RuntimeError as e:
            if "2207027" not in str(e) or tentativa == 7:
                raise
            print("ainda não está pronto, tentando de novo em 15 s", flush=True)
            time.sleep(15)


def detecta(tk):
    """A chave pode ser do login do Instagram (graph.instagram.com) ou do Facebook/usuário do sistema (graph.facebook.com)."""
    global API, TIPO
    try:
        me = req("GET", "https://graph.instagram.com/v23.0/me?" + urllib.parse.urlencode({"fields": "user_id,username", "access_token": tk}))
        API, TIPO = "https://graph.instagram.com/v23.0", "instagram"
        return me["user_id"], me.get("username")
    except Exception as e1:
        try:
            me = req("GET", f"https://graph.facebook.com/v23.0/{IG_USER_ID}?" + urllib.parse.urlencode({"fields": "username", "access_token": tk}))
            API, TIPO = "https://graph.facebook.com/v23.0", "facebook"
            return IG_USER_ID, me.get("username")
        except Exception as e2:
            raise RuntimeError(f"a chave não funcionou em nenhum dos dois endereços. instagram: {e1} | facebook: {e2}")


def salvar_metricas(uid, nome, tk, pub):
    """Grava metricas.json (números de cada post e da conta) para o painel de marketing. Não publica nada."""
    caminho = os.path.join(AQUI, "metricas.json")
    antigo = json.load(open(caminho, encoding="utf-8")) if os.path.exists(caminho) else {}
    pub_ids = {v["media_id"] for v in pub.values() if v.get("media_id")}
    midias = req("GET", f"{API}/{uid}/media?" + urllib.parse.urlencode({"fields": "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count", "limit": 100, "access_token": tk})).get("data", [])
    posts = []
    for m in midias:
        p = {"id": m["id"], "data": m.get("timestamp"), "tipo": m.get("media_product_type") or m.get("media_type"),
             "link": m.get("permalink"), "legenda": (m.get("caption") or "")[:90].replace(chr(10), " "),
             "curtidas": m.get("like_count"), "comentarios": m.get("comments_count"), "pelo_robo": m["id"] in pub_ids}
        for met, chave in (("reach", "alcance"), ("views", "visualizacoes"), ("saved", "salvos"), ("shares", "compartilhamentos"), ("follows", "seguiram")):
            try:
                r = req("GET", f"{API}/{m['id']}/insights?" + urllib.parse.urlencode({"metric": met, "access_token": tk}))
                p[chave] = r["data"][0]["values"][0]["value"] if r.get("data") else None
            except Exception:
                p[chave] = None
        posts.append(p)
    conta = {}
    try:
        conta = req("GET", f"{API}/{uid}?" + urllib.parse.urlencode({"fields": "followers_count,media_count", "access_token": tk}))
    except Exception as e:
        print("conta: erro", e)
    hoje = datetime.now(timezone.utc).date().isoformat()
    historico = [h for h in antigo.get("historico", []) if h.get("dia") != hoje]
    historico.append({"dia": hoje, "seguidores": conta.get("followers_count"), "posts": conta.get("media_count")})
    json.dump({"conta": nome, "lido_em": datetime.now(timezone.utc).isoformat(), "seguidores": conta.get("followers_count"),
               "historico": historico[-400:], "posts": posts}, open(caminho, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"metricas.json gravado: {len(posts)} posts, {conta.get('followers_count')} seguidores")


def main():
    agenda = json.load(open(os.path.join(AQUI, "agenda.json"), encoding="utf-8"))
    pub_path = os.path.join(AQUI, "publicados.json")
    pub = json.load(open(pub_path, encoding="utf-8")) if os.path.exists(pub_path) else {}
    agora = datetime.now(timezone.utc)
    # publicado no Instagram = tem "status"; o campo "facebook" sozinho não conta
    no_ig = lambda i: bool(pub.get(i, {}).get("status"))

    if "--conferir" in sys.argv:
        for it in agenda:
            q = datetime.fromisoformat(it["quando"])
            falta = [a for a in it["arquivos"] + ([it["capa"]] if it.get("capa") else []) if not os.path.exists(os.path.join(AQUI, a))]
            st = "PUBLICADO" if no_ig(it["id"]) else ("ARQUIVO FALTANDO " + str(falta) if falta else "ok")
            print(f"{q:%d/%m %H:%M}  {it['tipo']:9} {'grid' if it.get('grid', it['tipo'] != 'reel') else 'só reels'}  {it['id']:28} {len(it['legenda']):4} car.  {st}")
        return

    if not os.environ.get("IG_TOKEN") and not os.path.exists(os.path.join(AQUI, "token.enc")):
        print("aguardando o token da Meta (segredo IG_TOKEN); nada a fazer")
        return
    tk = token()
    uid, nome = detecta(tk)
    print(f"conta: @{nome}  (chave do tipo {TIPO})")
    if nome != CONTA:
        sys.exit(f"PAROU: a chave é da conta @{nome}, e este robô só publica na @{CONTA}")
    if "--metricas-json" in sys.argv:
        salvar_metricas(uid, nome, tk, pub)
        return
    if "--metricas" in sys.argv:
        pub_ids = {v["media_id"]: k for k, v in pub.items() if v.get("media_id")}
        midias = req("GET", f"{API}/{uid}/media?" + urllib.parse.urlencode({"fields": "id,caption,media_type,media_product_type,timestamp,like_count,comments_count", "limit": 50, "access_token": tk})).get("data", [])
        print("data | tipo | curtidas | coment. | alcance | views | salvos | compart. | seguiram | robô | início da legenda")
        for m in midias:
            ins = {}
            for met in ("reach", "views", "saved", "shares", "follows"):
                try:
                    r = req("GET", f"{API}/{m['id']}/insights?" + urllib.parse.urlencode({"metric": met, "access_token": tk}))
                    ins[met] = r["data"][0]["values"][0]["value"] if r.get("data") else "-"
                except Exception as e:
                    ins[met] = "x"
            print(f"{m['timestamp'][:16]} | {m.get('media_product_type','')}/{m['media_type']} | {m.get('like_count','-')} | {m.get('comments_count','-')} | {ins['reach']} | {ins['views']} | {ins['saved']} | {ins['shares']} | {ins['follows']} | {'sim' if m['id'] in pub_ids else ''} | {(m.get('caption') or '')[:50].replace(chr(10),' ')}")
        try:
            acc = req("GET", f"{API}/{uid}?" + urllib.parse.urlencode({"fields": "followers_count,media_count", "access_token": tk}))
            print("conta:", acc)
        except Exception as e:
            print("conta: erro", e)
        return
    if "--teste" in sys.argv:
        lim = req("GET", f"{API}/{uid}/content_publishing_limit?" + urllib.parse.urlencode({"fields": "config,quota_usage", "access_token": tk}))
        print("limite de publicações:", json.dumps(lim))
        try:  # página do Facebook: só nomes, números e permissões; nunca a chave
            pm = req("GET", "https://graph.facebook.com/v23.0/me/permissions?" + urllib.parse.urlencode({"access_token": tk}))["data"]
            print("permissões:", ", ".join(sorted(x["permission"] for x in pm if x.get("status") == "granted")))
            pg = req("GET", "https://graph.facebook.com/v23.0/me/accounts?" + urllib.parse.urlencode({"fields": "id,name,tasks", "access_token": tk}))["data"]
            print("páginas:", json.dumps(pg, ensure_ascii=False))
        except Exception as e:
            print("páginas: não consegui ler", str(e)[:300])
        try:  # validade e permissões da chave (a chave em si nunca é mostrada)
            dt = req("GET", "https://graph.facebook.com/debug_token?" + urllib.parse.urlencode({"input_token": tk, "access_token": tk}))["data"]
            dia = lambda v: datetime.fromtimestamp(v, timezone.utc).isoformat() if v else "não vence"
            print("chave: tipo", dt.get("type"), "| vence:", dia(dt.get("expires_at")), "| acesso aos dados até:", dia(dt.get("data_access_expires_at")), "| permissões:", dt.get("scopes"))
        except Exception as e:
            print("validade da chave: não consegui ler", str(e)[:200].replace(tk, "***"))
        facebook.teste(IG_USER_ID)
        print("TESTE OK: nada foi publicado")
        return

    if "--renovar" in sys.argv:
        if TIPO == "instagram" and os.environ.get("IG_TOKEN_KEY"):
            renovar(tk)
        return

    # trava: só publica depois do "pode" do Arthur (ligado.txt com a palavra sim)
    lig = os.path.join(AQUI, "ligado.txt")
    if not os.path.exists(lig) or open(lig, encoding="utf-8").read().strip().lower() != "sim":
        print("robô desligado (ligado.txt não diz sim): nada publicado")
        return

    # espera o próximo vídeo, se faltar pouco, para sair no horário certo
    prox = min((q for it in agenda if not no_ig(it["id"]) and (q := datetime.fromisoformat(it["quando"])) > agora), default=None)
    atrasado = any(not no_ig(it["id"]) and datetime.fromisoformat(it["quando"]) <= agora for it in agenda)
    if prox and not atrasado and prox - agora <= ESPERA_MAX:
        print(f"esperando até {prox:%d/%m %H:%M}", flush=True)
        time.sleep((prox - agora).total_seconds() + 5)
        agora = datetime.now(timezone.utc)

    def salvar():
        with open(pub_path, "w", encoding="utf-8") as f:
            json.dump(pub, f, ensure_ascii=False, indent=1)

    erros = 0
    for it in sorted(agenda, key=lambda x: x["quando"]):
        q = datetime.fromisoformat(it["quando"])
        if no_ig(it["id"]) or q > agora:
            continue
        if agora - q > ATRASO_MAX:
            print(f"pulado (passou do horário há mais de 12 h): {it['id']}")
            pub.setdefault(it["id"], {}).update(status="pulado", em=agora.isoformat())
            continue
        try:
            mid = publica(it, uid, tk)
            pub.setdefault(it["id"], {}).update(status="publicado", media_id=mid, em=agora.isoformat())
            print("publicado:", it["id"], mid)
        except Exception as e:
            erros += 1
            print("ERRO:", it["id"], e)
            if it.get("sequencia"):  # mosaico: um quadrado fora de ordem estraga o desenho
                print("parou: o mosaico precisa sair em ordem")
                break
        salvar()

    # Facebook por último e isolado: um erro aqui nunca muda o resultado do Instagram
    try:
        facebook.rodar(agenda, pub, agora, ATRASO_MAX, BASE, IG_USER_ID, salvar)
    except Exception as e:
        print("::warning::facebook: erro inesperado:", type(e).__name__)

    # renova o token uma vez por semana (segunda-feira, na primeira rodada depois das 9h UTC)
    if TIPO == "instagram" and os.environ.get("IG_TOKEN_KEY") and agora.weekday() == 0 and 9 <= agora.hour < 10:
        renovar(tk)
    sys.exit(1 if erros else 0)


if __name__ == "__main__":
    main()
