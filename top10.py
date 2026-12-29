"""TOP 10 momentos de GTA 6 da semana: vídeo longo 16:9 do canal Connexion (@ConnexionCortesGTA6).

Lê o job da variável JOB (o n8n manda todo domingo via repository_dispatch, event_type "top10"):
{"id": "top10-20261206", "teste": false, "periodo": "29/11 a 05/12",
 "candidatos": [{"clip_id", "url", "title", "views", "streamer", "video_id", "vod_offset", "duration"}, ...]}
Os candidatos vêm do mais visto para o menos visto (no máximo 2 por streamer, uns 14 para sobrar reserva).

Para cada candidato: baixa o trecho da VOD em volta do clipe (contexto antes e reação depois, 30 a 60 s; sem VOD
pública usa o próprio clipe), descarta momento "só câmera" e para quando tiver 10. Monta: abertura, e do #10 ao #1
uma cartela com a posição e o streamer seguida do clipe com faixa de crédito. O #1 fica para o fim (segura até o fim).
Sobe no YouTube pela API (secrets YT_CONNEXION_*), com capítulos e créditos na descrição, e tenta pôr a capa
(precisa do canal verificado por telefone). Grava out/<id>.json; o mp4 vai como artefato do Actions (passa de 100 MB,
não cabe no GitHub Pages).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import corte

HERE = Path(__file__).parent
FONTE = str(HERE / "fonts" / "Anton-Regular.ttf")
W, H, FPS = 1920, 1080, 30
VERDE, BRANCO, PRETO = (34, 229, 91), (255, 255, 255), (8, 10, 16)
CARTELA, ABERTURA, FAIXA = 2.5, 3.5, 5.0  # segundos
# Música de fundo bem baixa (pedido de 30/11/2026): "If I Had a Chicken", Kevin MacLeod, CC BY 4.0. Sem o arquivo, o
# vídeo sai sem música. O crédito exigido pela licença entra na descrição.
MUSICA = HERE / "musica" / "if_i_had_a_chicken.mp3"
VOLUME_MUSICA = 0.06  # ~ -24 dB sob a fala dos streamers
CREDITO_MUSICA = ("Música: \"If I Had a Chicken\" Kevin MacLeod (incompetech.com)\n"
                  "Licensed under Creative Commons: By Attribution 4.0\nhttps://creativecommons.org/licenses/by/4.0/")
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", str(FPS),
       "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]


def f(tam: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONTE, tam)


def run(*a):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)


def tempo(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def nome(s: str) -> str:
    return s.rstrip("_").upper()


def card_png(path: Path, topo: str, grande: str, baixo: str):
    im = Image.new("RGB", (W, H), PRETO)
    d = ImageDraw.Draw(im)
    for x in range(0, W, 6):  # faixa verde fina no topo
        d.line([(x, 0), (x, 10)], fill=VERDE, width=6)
    d.text((W / 2, 330), topo, font=f(64), fill=VERDE, anchor="mm")
    d.text((W / 2, 540), grande, font=f(260), fill=BRANCO, anchor="mm")
    d.text((W / 2, 760), baixo, font=f(72), fill=BRANCO, anchor="mm")
    im.save(path)


def faixa_png(path: Path, pos: int, streamer: str, titulo: str):
    """Faixa de crédito no canto inferior esquerdo nos primeiros segundos do clipe."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    t1, t2 = f"#{pos}  {nome(streamer)}", (titulo or "")[:60].upper()
    larg = max(d.textlength(t1, font=f(54)), d.textlength(t2, font=f(36))) + 80
    d.rounded_rectangle([50, H - 230, 50 + larg, H - 60], radius=22, fill=(8, 10, 16, 215))
    d.rectangle([50, H - 230, 64, H - 60], fill=VERDE + (255,))
    d.text((90, H - 195), t1, font=f(54), fill=VERDE, anchor="la")
    d.text((90, H - 118), t2, font=f(36), fill=BRANCO, anchor="la")
    d.text((W - 60, 50), f"TWITCH.TV/{nome(streamer)}", font=f(34), fill=(255, 255, 255, 200), anchor="ra")
    im.save(path)


def segmento_card(png: Path, dur: float, out: Path):
    run("-loop", "1", "-t", f"{dur}", "-i", str(png), "-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", "fade=in:0:8", *ENC, "-shortest", str(out))


def segmento_clipe(src: str, png: Path, out: Path):
    vf = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps={FPS},"
          f"format=yuv420p[v];[v][1:v]overlay=0:0:enable='between(t,0,{FAIXA})'[o]")
    run("-i", src, "-i", str(png), "-filter_complex", vf, "-map", "[o]", "-map", "0:a?", *ENC, str(out))


def momento(c: dict) -> float:
    """Segundo, dentro do arquivo baixado, em que o momento do clipe acontece (o trecho da VOD começa antes dele)."""
    dur = float(c.get("duration") or 30)
    ini = corte.janela(float(c["vod_offset"]), dur)[0] if c.get("_vod") else 0.0
    inicio_clipe = float(c["vod_offset"]) - ini if c.get("_vod") else 0.0
    return inicio_clipe + dur * .6


def _rosto(png: Path):
    """Maior rosto do quadro (1920x1080): (centro x, centro y, largura) ou None."""
    import cv2
    img = cv2.imread(str(png))
    small = cv2.resize(img, (960, 540))
    det = cv2.FaceDetectorYN.create(corte.MODEL, "", (960, 540), 0.6)
    _, faces = det.detect(small)
    if faces is None or not len(faces):
        return None
    fx, fy, fw, fh = max(faces, key=lambda r: r[2])[:4]
    return (fx + fw / 2) * 2, (fy + fh / 2) * 2, fw * 2


def capa(src: str, out: Path, periodo: str, streamer: str, t: float, linha: str = "DE GTA 6"):
    """Capa 1280x720: jogo escurecido no fundo, rosto do streamer em close à direita (câmera recortada do quadro do
    momento) e 'TOP 10 / GTA 6 DA SEMANA' à esquerda. Sem câmera detectada, só o texto sobre o quadro."""
    q = Path("/tmp/capa_q.png")
    t = min(max(.5, t), max(.5, corte.duracao(src) - .5))
    run("-ss", f"{t:.2f}", "-i", src, "-frames:v", "1", "-vf", "scale=1920:1080", str(q))
    quadro = Image.open(q).convert("RGB")
    im = quadro.resize((1280, 720)).filter(ImageFilter.GaussianBlur(4))
    im = Image.blend(im, Image.new("RGB", im.size, PRETO), .55)
    cam = corte.achar_cam(src, None)
    rosto_xy = _rosto(q) if cam else None
    if cam:
        x, y, w, h = (float(v) for v in cam.split(","))
        if rosto_xy:  # centraliza no rosto, com ombros (lado = 3,2x a largura do rosto, sem sair da câmera)
            cx, cy, fw = rosto_xy
            lado = min(max(fw * 3.2, h * .5), min(w, h))
            cx = min(max(cx, x + lado / 2), x + w - lado / 2)
            cy = min(max(cy + fw * .25, y + lado / 2), y + h - lado / 2)
        else:
            lado = min(w, h) * .9
            cx, cy = x + w / 2, y + h / 2
        box = [max(0, cx - lado / 2), max(0, cy - lado / 2), min(1920, cx + lado / 2), min(1080, cy + lado / 2)]
        rosto = quadro.crop([int(v) for v in box]).resize((600, 600))
        moldura = Image.new("RGB", (616, 616), VERDE)
        moldura.paste(rosto, (8, 8))
        im.paste(moldura, (640, 52))
    d = ImageDraw.Draw(im)
    d.text((48, 50), "TOP 10", font=f(200), fill=VERDE, anchor="la", stroke_width=6, stroke_fill=PRETO)
    d.text((54, 300), "MOMENTOS", font=f(86), fill=BRANCO, anchor="la", stroke_width=5, stroke_fill=PRETO)
    d.text((54, 400), linha, font=f(86), fill=BRANCO, anchor="la", stroke_width=5, stroke_fill=PRETO)
    d.text((54, 500), "DA SEMANA", font=f(86), fill=BRANCO, anchor="la", stroke_width=5, stroke_fill=PRETO)
    d.text((54, 640), f"#1 {nome(streamer)}  ·  {periodo}", font=f(44), fill=VERDE, anchor="la", stroke_width=4,
           stroke_fill=PRETO)
    im.save(out, "JPEG", quality=90)


def main():
    job = json.loads(os.environ["JOB"])
    jid, periodo = job["id"], job.get("periodo", "")
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    tmp = Path("/tmp/top10")
    tmp.mkdir(exist_ok=True)
    corte.ALVO, corte.MINIMO, corte.MAXIMO = 50.0, 30.0, 60.0  # contexto da VOD em volta de cada clipe

    escolhidos, pulados, vistos = [], [], {}
    for i, c in enumerate(job["candidatos"]):
        if len(escolhidos) == 10:
            break
        if vistos.get(c["streamer"], 0) >= 2:
            continue
        src = str(tmp / f"src_{i}.mp4")
        erro = corte.baixar(c, src)
        c["_vod"] = not erro
        if erro:  # sem VOD pública: o próprio clipe
            r = subprocess.run(["yt-dlp", "-q", "--no-warnings", "-f", "best[height<=1080]", "--force-overwrites",
                                "-o", src, c["url"]], capture_output=True, text=True)
            if r.returncode != 0 or not Path(src).exists():
                pulados.append({"clip_id": c["clip_id"], "motivo": "download"})
                continue
        so_cam, larg = corte.so_camera(src)
        print(c["clip_id"], c["streamer"], c.get("views"), "rostos:", larg, "-> so camera" if so_cam else "-> ok", flush=True)
        if so_cam:
            pulados.append({"clip_id": c["clip_id"], "motivo": "so_camera"})
            continue
        vistos[c["streamer"]] = vistos.get(c["streamer"], 0) + 1
        escolhidos.append((c, src))

    res = {"id": jid, "tipo": "top10", "teste": job.get("teste", False), "pulados": pulados}
    if len(escolhidos) < 5:
        res["status"] = "sem_corte"
        (out / f"{jid}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "historico_add.json").write_text("[]")
        print(json.dumps(res, ensure_ascii=False))
        return

    n = len(escolhidos)
    ranking = list(enumerate(escolhidos, start=1))  # 1 = mais visto
    # 29/12/2026: o Connexion passou a ter outros jogos; texto "de GTA 6" so quando o TOP inteiro for de GTA 6
    jogos = []
    for c, _ in escolhidos:
        j = corte.jogo(c)
        j = "GTA 6" if corte.eh_gta(j) else j
        if j not in jogos:
            jogos.append(j)
    so_gta = jogos == ["GTA 6"]
    partes, capitulos, t = [], [], 0.0
    png = tmp / "abertura.png"
    card_png(png, "CONNEXION CORTES GTA VI" if so_gta else "CONNEXION CORTES", f"TOP {n}", f"MOMENTOS DA SEMANA · {periodo}")
    seg = tmp / "seg_abertura.mp4"
    segmento_card(png, ABERTURA, seg)
    partes.append(seg)
    capitulos.append((0.0, "Abertura"))
    t += corte.duracao(seg)
    for pos, (c, src) in reversed(ranking):  # do #n ao #1
        titulo = corte.titulo(c.get("title", ""), c["streamer"])
        png_c, png_f = tmp / f"card_{pos}.png", tmp / f"faixa_{pos}.png"
        card_png(png_c, "TOP DA SEMANA", f"#{pos}", nome(c["streamer"]))
        faixa_png(png_f, pos, c["streamer"], titulo)
        sc, sv = tmp / f"seg_card_{pos}.mp4", tmp / f"seg_clip_{pos}.mp4"
        segmento_card(png_c, CARTELA, sc)
        segmento_clipe(src, png_f, sv)
        capitulos.append((t, f"#{pos} {c['streamer']}: {titulo}"))
        partes += [sc, sv]
        t += corte.duracao(sc) + corte.duracao(sv)
    lista = tmp / "lista.txt"
    lista.write_text("".join(f"file '{p}'\n" for p in partes))
    video = out / f"{jid}.mp4"
    com_musica = MUSICA.exists()
    destino = tmp / "sem_musica.mp4" if com_musica else video
    run("-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", "-movflags", "+faststart", str(destino))
    total = corte.duracao(destino)
    if com_musica:  # música em loop, bem baixa, com fade no começo e no fim; o vídeo é copiado sem recodificar
        run("-i", str(destino), "-stream_loop", "-1", "-i", str(MUSICA), "-filter_complex",
            f"[1:a]volume={VOLUME_MUSICA},afade=t=in:d=2,afade=t=out:st={max(0, total - 4):.1f}:d=4[m];"
            "[0:a][m]amix=inputs=2:duration=first:normalize=0[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
            "-movflags", "+faststart", str(video))
    um = ranking[0][1]
    jpg = out / f"{jid}.jpg"
    capa(um[1], jpg, periodo, um[0]["streamer"], momento(um[0]), "DE GTA 6" if so_gta else "DAS LIVES")

    streamers = sorted({c["streamer"] for _, (c, _) in ranking}, key=lambda s: -sum(
        int(c.get("views") or 0) for _, (c, _) in ranking if c["streamer"] == s))
    destaque = ", ".join(s.rstrip("_").capitalize() for s in streamers[:2])
    titulo_yt = f"TOP {n} MOMENTOS {'DE GTA 6' if so_gta else 'DAS LIVES'} DA SEMANA ({periodo}) | {destaque} e mais"[:100]
    desc = (f"Os {n} momentos mais vistos das lives {'de GTA 6' if so_gta else '(' + ', '.join(jogos) + ')'} da semana ({periodo}), do #{n} ao #1, escolhidos pelas views dos "
            f"clipes na Twitch.\n\n" + "\n".join(f"{tempo(s)} {nome_}" for s, nome_ in capitulos) +
            "\n\nCréditos (assista às lives):\n" + "\n".join(f"{s}: https://twitch.tv/{s}" for s in streamers) +
            "\n\nTodo domingo um TOP 10 novo. Os Shorts diários estão no canal.\n\n" +
            (CREDITO_MUSICA + "\n\n" if com_musica else "") + ("#gta6 #gtavi #gta #cortes #top10" if so_gta else "#cortes #top10 #gameplay " + " ".join("#" + re.sub(r"[^a-z0-9]", "", j.lower()) for j in jogos[:4])))
    tags = (["gta 6", "gta vi", "gta 6 momentos", "top 10 gta 6", "cortes gta 6", "melhores momentos gta 6"] if so_gta else
            ["top 10", "melhores momentos", "cortes de live", "gameplay"] + [j.lower() for j in jogos[:6]]) + streamers
    yt = None
    if not job.get("teste") and os.environ.get("YT_CONNEXION_REFRESH_TOKEN"):
        import youtube
        yt = youtube.upload(str(video), titulo_yt, desc, tags, job.get("publicar_em"), "YT_CONNEXION_")
        if yt.get("status") == "ok":
            yt["capa"] = youtube.capa(yt["id"], str(jpg), "YT_CONNEXION_")
        print("youtube:", yt, flush=True)
    res.update({"status": "ok", "duracao": round(total, 1), "titulo_yt": titulo_yt, "descricao_yt": desc, "youtube": yt,
                "clipes": [{"pos": pos, "clip_id": c["clip_id"], "streamer": c["streamer"], "views": c.get("views")}
                           for pos, (c, _) in ranking]})
    (out / f"{jid}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    # clipes do TOP 10 ficam livres para os Shorts diários (o TOP 10 é resumo da semana): histórico não muda
    (out / "historico_add.json").write_text("[]")
    print(json.dumps({k: res[k] for k in ("id", "status", "duracao", "titulo_yt", "youtube")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
