#!/usr/bin/env python3
"""
Motor de Boletins Personalizados + Deduplicação SQLite — Radar PNCP Express
Inspirado em lucianoon/vigia-licitacoes:
- Lê docs/dados_licitacoes.json e clientes.json
- Usa SQLite (radar_pncp.db) para garantir que NENHUM cliente receba o mesmo edital 2x
- Gera boletins prontos em boletins_clientes/ (modo --dry-run padrão)
- Envia e-mails reais via Gmail SMTP quando SMTP_USER e SMTP_APP_PASSWORD estiverem no ambiente e usar --enviar
"""

from __future__ import annotations
import argparse
import json
import os
import re
import smtplib
import sqlite3
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "site" / "dados_licitacoes.json"
CLIENTES_FILE = BASE_DIR / "clientes.json"
DB_FILE = BASE_DIR / "radar_pncp.db"
OUT_DIR = BASE_DIR / "boletins_clientes"


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS envios (
            cliente_email TEXT NOT NULL,
            edital_id TEXT NOT NULL,
            enviado_em TEXT NOT NULL,
            PRIMARY KEY (cliente_email, edital_id)
        )
        """
    )
    conn.commit()


def ja_enviado(conn: sqlite3.Connection, email: str, edital_id: str) -> bool:
    cur = conn.execute(
        "SELECT 1 FROM envios WHERE cliente_email = ? AND edital_id = ?",
        (email, edital_id),
    )
    return cur.fetchone() is not None


def registrar_envios(conn: sqlite3.Connection, email: str, ids: list[str]) -> None:
    agora = datetime.now().isoformat(timespec="seconds")
    conn.executemany(
        "INSERT OR IGNORE INTO envios (cliente_email, edital_id, enviado_em) VALUES (?, ?, ?)",
        [(email, eid, agora) for eid in ids],
    )
    conn.commit()


def filtrar_para_cliente(oportunidades: list[dict], cliente: dict) -> list[dict]:
    ufs = {u.upper() for u in cliente.get("ufs", []) if u}
    palavras = [p.lower() for p in cliente.get("palavras_chave", []) if p]
    resultado = []
    for op in oportunidades:
        if ufs and (op.get("uf") or "").upper() not in ufs:
            continue
        texto = f"{op.get('objeto', '')} {op.get('nicho', '')} {op.get('orgao', '')}".lower()
        if palavras and not any(p in texto for p in palavras):
            continue
        resultado.append(op)
    return resultado


def formatar_boletim(cliente: dict, ops: list[dict]) -> tuple[str, str]:
    hoje = datetime.now().strftime("%d/%m/%Y")
    assunto = f"[Radar PNCP] {len(ops)} novas licitações abertas para {cliente['nome']} ({hoje})"
    linhas = [
        f"Olá, equipe {cliente['nome']}!",
        "",
        f"Encontramos {len(ops)} nova(s) oportunidade(s) aberta(s) no PNCP (sem repetições) compatíveis com seus filtros em {hoje}:",
        "",
    ]
    for i, op in enumerate(ops[:15], 1):
        val = op.get("valor_estimado") or 0
        val_str = f"R$ {val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if val > 0 else "Consultar no edital"
        linhas.extend([
            f"{i}. [{op.get('uf') or 'BR'}] {op.get('orgao')}",
            f"   Modalidade: {op.get('modalidade')} | Encerramento: {op.get('encerramento')}",
            f"   Valor estimado: {val_str}",
            f"   Objeto: {op.get('objeto')}",
            f"   Link oficial PNCP: {op.get('link_pncp')}",
            "",
        ])
    linhas.extend([
        "---",
        "Radar PNCP Express (Norteia Lab) • contato.norteialab+radar@gmail.com",
        "Aviso: Boletim informativo baseado na API aberta do PNCP. Confira sempre edital completo, anexos e prazos diretamente no portal oficial.",
    ])
    return assunto, "\n".join(linhas)


def enviar_email_smtp(destinatario: str, assunto: str, corpo: str) -> None:
    smtp_user = os.environ.get("SMTP_USER", "contato.norteialab@gmail.com")
    smtp_pass = os.environ.get("SMTP_APP_PASSWORD", "")
    if not smtp_pass:
        raise RuntimeError("Defina SMTP_APP_PASSWORD (Senha de App do Gmail) para enviar e-mails reais.")

    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = f"Radar PNCP Express <{smtp_user}>"
    msg["To"] = destinatario
    msg["Reply-To"] = "contato.norteialab+radar@gmail.com"
    msg.set_content(corpo)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(smtp_user, smtp_pass)
        server.send_message(msg)


def main() -> None:
    parser = argparse.ArgumentParser(description="Gera/envia boletins PNCP deduplicados por cliente.")
    parser.add_argument("--enviar", action="store_true", help="Envia e-mails reais via Gmail SMTP (requer SMTP_APP_PASSWORD).")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dados = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    oportunidades = dados.get("oportunidades", [])
    clientes = json.loads(CLIENTES_FILE.read_text(encoding="utf-8"))

    conn = sqlite3.connect(DB_FILE)
    init_db(conn)

    for cli in clientes:
        if not cli.get("ativo", True):
            continue
        email = cli["email"]
        candidatas = filtrar_para_cliente(oportunidades, cli)
        novas = [op for op in candidatas if not ja_enviado(conn, email, op["id"])]

        slug = re.sub(r"[^a-z0-9]+", "_", cli["nome"].lower()).strip("_")
        if not novas:
            print(f"[SEM NOVIDADES] {cli['nome']}: 0 editais inéditos.")
            continue

        assunto, corpo = formatar_boletim(cli, novas)
        arquivo = OUT_DIR / f"{slug}_{datetime.now().strftime('%Y%m%d')}.txt"
        arquivo.write_text(f"ASSUNTO: {assunto}\nPARA: {email}\n\n{corpo}\n", encoding="utf-8")

        if args.enviar:
            enviar_email_smtp(email, assunto, corpo)
            registrar_envios(conn, email, [op["id"] for op in novas])
            print(f"[ENVIADO] {cli['nome']} ({email}) -> {len(novas)} editais inéditos.")
        else:
            print(f"[DRY-RUN OK] {cli['nome']} -> {len(novas)} editais inéditos salvos em {arquivo.name}")

    conn.close()


if __name__ == "__main__":
    main()
