"""Publica na página "Nudge PME" do Facebook os mesmos vídeos (reels) do Instagram. Chamado no fim do publicar.py.

Regras:
- Usa chave própria (segredo FB_TOKEN). Sem chave, não faz nada. Nada aqui altera ou interrompe o Instagram.
- Trava: só publica na página com o nome exato PAGINA (e, quando a Meta informa, ligada à @nudgepme_ia).
- Registro em publicados.json, dentro do item, no campo "facebook":
    enviando / incerto  o pedido de publicar pode ter chegado à Meta: NUNCA envia de novo, só consulta
    publicado           saiu
    erro                com certeza não saiu: tenta de novo, no máximo MAX_TENTATIVAS vezes
"""
import json, os, re, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime

G = "https://graph.facebook.com/v23.0"
UP = "https://rupload.facebook.com/video-upload/v23.0"
PAGINA = "Nudge PME"
SITE = "pme.nudgeconsult.com.br"
MAX_TENTATIVAS = 3


class Recusado(Exception):
    """A Meta respondeu não (4xx): com certeza nada foi publicado."""


def chama(metodo, url, dados=None, cab=None):
    """A chave vai no cabeçalho, nunca no endereço nem no registro (o repositório é público)."""
    corpo = urllib.parse.urlencode(dados).encode() if dados is not None else None
    r = urllib.request.Request(url, data=corpo, method=metodo, headers=cab or {})
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        txt = f"{metodo} {url.split('?')[0]} -> {e.code}: {e.read().decode(errors='ignore')[:400]}"
        raise (Recusado if 400 <= e.code < 500 else RuntimeError)(txt) from None


def limpa(e, *chaves):
    s = str(e)
    for c in chaves:
        if c:
            s = s.replace(c, "***")
    return s.replace("\n", " ")[:400]


def pagina(tk, ig_id):
    """(número, chave da página, tarefas) da Nudge PME, ou erro se a chave não alcançar exatamente essa página."""
    cab = {"Authorization": f"Bearer {tk}"}
    lista = chama("GET", f"{G}/me/accounts?fields=id,name,tasks,access_token&limit=100", cab=cab).get("data", [])
    certas = [p for p in lista if p.get("name") == PAGINA and p.get("access_token")]
    if len(certas) != 1:
        raise RuntimeError(f"a chave precisa alcançar uma página chamada {PAGINA}; encontrei {len(certas)}")
    p = certas[0]
    try:
        lig = chama("GET", f"{G}/{p['id']}?fields=instagram_business_account", cab={"Authorization": f"Bearer {p['access_token']}"})
        ig = (lig.get("instagram_business_account") or {}).get("id")
    except Exception:
        ig = None  # a Meta não informou: vale a trava do nome
    if ig and ig != ig_id:
        raise RuntimeError("a página encontrada está ligada a outro Instagram")
    return p["id"], p["access_token"], p.get("tasks") or []


def legenda(txt):
    """No Facebook não existe "link na bio": vai o endereço do site."""
    return re.sub(r"link na bio\.?", f"Acesse {SITE}", txt, flags=re.I)


def situacao(vid, ptk):
    st = chama("GET", f"{G}/{vid}?fields=status", cab={"Authorization": f"Bearer {ptk}"}).get("status", {})
    fase = st.get("publishing_phase") or {}
    if fase.get("publish_status") == "published":
        return "publicado"
    if "error" in (st.get("video_status"), fase.get("status"), fase.get("publish_status"), (st.get("processing_phase") or {}).get("status")):
        return "erro"
    return "andando"


def acompanha(vid, ptk, limite=300, pausa=10):
    """Resultado final: publicado, erro ou incerto (não deu para saber dentro do limite)."""
    t0 = time.time()
    while True:
        try:
            s = situacao(vid, ptk)
        except Exception:
            s = "andando"
        if s != "andando":
            return s
        if time.time() - t0 >= limite:
            return "incerto"
        time.sleep(pausa)


def rodar(agenda, pub, agora, atraso_max, base, ig_id, salvar, tk=None):
    """salvar() grava publicados.json. Devolve quantos falharam."""
    tk = (tk if tk is not None else os.environ.get("FB_TOKEN", "")).strip()
    if not tk:
        print("facebook: sem chave ainda (segredo FB_TOKEN); só Instagram")
        return 0
    fila = []
    for it in sorted(agenda, key=lambda x: x["quando"]):
        q, fb = datetime.fromisoformat(it["quando"]), pub.get(it["id"], {}).get("facebook", {})
        if it["tipo"] != "reel" or fb.get("status") == "publicado":
            continue
        if fb.get("status") in ("enviando", "incerto"):
            if agora - q <= atraso_max:
                fila.append(it)  # só consulta
        elif q <= agora and agora - q <= atraso_max and fb.get("tentativas", 0) < MAX_TENTATIVAS:
            fila.append(it)
    if not fila:
        print("facebook: nada na hora")
        return 0
    try:
        pid, ptk, _ = pagina(tk, ig_id)
    except Exception as e:
        print("::warning::facebook: não publiquei:", limpa(e, tk))
        return len(fila)

    falhas = 0
    for it in fila:
        # "facebook" fica dentro do item, sem criar "status": o Instagram continua sabendo se ele próprio já publicou
        fb = pub.setdefault(it["id"], {}).setdefault("facebook", {})
        try:
            if fb.get("status") in ("enviando", "incerto"):
                fb["status"] = acompanha(fb["video_id"], ptk, limite=0)
            else:
                fb["tentativas"] = fb.get("tentativas", 0) + 1
                cab = {"Authorization": f"Bearer {ptk}"}
                vid = chama("POST", f"{G}/{pid}/video_reels", {"upload_phase": "start"}, cab)["video_id"]
                chama("POST", f"{UP}/{vid}", {}, {"Authorization": f"OAuth {ptk}",
                                                "file_url": base + urllib.parse.quote(it["arquivos"][0])})
                fb.update(status="enviando", video_id=vid)
                salvar()  # antes do pedido de publicar: se a rodada cair aqui, a próxima não repete
                try:
                    chama("POST", f"{G}/{pid}/video_reels", {"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
                                                              "description": legenda(it["legenda"])}, cab)
                except Recusado:
                    fb["status"] = "erro"
                    raise
                except Exception as e:
                    print("facebook: sem resposta clara, vou consultar:", limpa(e, tk, ptk))
                fb["status"] = acompanha(vid, ptk)
        except Exception as e:
            if fb.get("status") not in ("enviando", "incerto"):
                fb["status"] = "erro"
            print("::warning::facebook ERRO:", it["id"], limpa(e, tk, ptk))
        fb["em"] = agora.isoformat()
        salvar()
        print("facebook:", fb["status"], it["id"], fb.get("video_id", ""))
        falhas += fb["status"] != "publicado"
    return falhas


def teste(ig_id):
    """Só confere a chave e a página. Não publica."""
    tk = os.environ.get("FB_TOKEN", "").strip()
    if not tk:
        print("facebook: sem chave ainda (segredo FB_TOKEN)")
        return
    try:
        pid, _, tarefas = pagina(tk, ig_id)
        pm = chama("GET", f"{G}/me/permissions", cab={"Authorization": f"Bearer {tk}"})["data"]
        tem = {x["permission"] for x in pm if x.get("status") == "granted"}
        falta = {"pages_show_list", "pages_read_engagement", "pages_manage_posts"} - tem
        print(f"facebook: página {PAGINA} ({pid}) | pode publicar: {'sim' if 'CREATE_CONTENT' in tarefas else 'NÃO'} | permissões faltando: {sorted(falta) or 'nenhuma'}")
    except Exception as e:
        print("facebook: não consegui:", limpa(e, tk))
