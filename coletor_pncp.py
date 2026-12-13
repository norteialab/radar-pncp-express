#!/usr/bin/env python3
"""
Coletor Oficial PNCP — Radar de Licitações para PMEs
Consulta a API pública do Portal Nacional de Contratações Públicas (pncp.gov.br),
aplica trava automática de compliance (exclui órgãos militares/bombeiros/forças armadas),
classifica por nicho comercial e gera dados JSON + boletim pronto para WhatsApp/E-mail.
"""

from __future__ import annotations
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
import requests

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "site" / "dados_licitacoes.json"
DOCS_DATA_FILE = BASE_DIR / "docs" / "dados_licitacoes.json"
BOLETIM_DIR = BASE_DIR / "boletins"

API_PROPOSTAS = "https://pncp.gov.br/api/consulta/v1/contratacoes/proposta"

# Trava de compliance militar: exclui automaticamente qualquer órgão militar/segurança pública estadual ou federal
TERMOS_EXCLUIDOS_COMPLIANCE = [
    "BOMBEIRO",
    "CBMSC",
    "CBM",
    "POLICIA MILITAR",
    "POLÍCIA MILITAR",
    "PMSC",
    "EXERCITO",
    "EXÉRCITO",
    "MARINHA",
    "AERONAUTICA",
    "AERONÁUTICA",
    "FORCAS ARMADAS",
    "FORÇAS ARMADAS",
    "COMANDO DO EXERCITO",
    "COMANDO DA MARINHA",
    "COMANDO DA AERONAUTICA",
    "SEGURANCA PUBLICA",
    "SEGURANÇA PÚBLICA",
]

NICHOS: dict[str, list[str]] = {
    "TI & Informática": [
        "COMPUTADOR", "NOTEBOOK", "SOFTWARE", "IMPRESSORA", "TONER", "REDE",
        "SERVIDOR", "INFORMATICA", "INFORMÁTICA", "TECNOLOGIA", "NUVEM", "LICENCA", "LICENÇA", "WIFI", "SWITCH"
    ],
    "Limpeza & Higiene": [
        "LIMPEZA", "HIGIENE", "SANEANTE", "DETERGENTE", "DESINFETANTE", "PAPEL HIGIENICO",
        "PAPEL HIGIÊNICO", "CONSERVACAO", "CONSERVAÇÃO", "ZELADORIA", "DEDETIZACAO", "DEDETIZAÇÃO"
    ],
    "Alimentos & Merenda": [
        "ALIMENT", "MERENDA", "GENEROS ALIMENTICIOS", "GÊNEROS ALIMENTÍCIOS", "HORTIFRUTI",
        "CARNE", "CAFE", "CAFÉ", "LANCHE", "REFEICAO", "REFEIÇÃO", "CESTAS BASICAS", "CESTAS BÁSICAS"
    ],
    "Papelaria & Escritório": [
        "EXPEDIENTE", "PAPELARIA", "ESCRITORIO", "ESCRITÓRIO", "MOBILIARIO", "MOBILIÁRIO",
        "CADEIRA", "MESA", "MATERIAL ESCOLAR", "DIDATICO", "DIDÁTICO", "GRAFICA", "GRÁFICA"
    ],
    "Manutenção & Obras": [
        "MANUTENCAO", "MANUTENÇÃO", "REFORMA", "OBRA", "ENGENHARIA", "ELETRIC", "ELÉTRIC",
        "HIDRAULIC", "HIDRÁULIC", "AR CONDICIONADO", "CLIMATIZACAO", "CLIMATIZAÇÃO", "PINTURA", "CONSTRUCAO", "CONSTRUÇÃO"
    ],
    "Saúde & Hospitalar": [
        "MEDICAMENTO", "HOSPITALAR", "ODONTOLOG", "ODONTOLÓG", "LABORATOR", "LABORATÓR",
        "AMBULANCIA", "AMBULÂNCIA", "CLINIC", "CLÍNIC", "SAUDE", "SAÚDE", "CURATIVO", "SERINGA"
    ],
    "Frota, Peças & Combustível": [
        "PECAS", "PEÇAS", "AUTOMOTIV", "VEICULO", "VEÍCULO", "PNEU", "COMBUSTIVEL", "COMBUSTÍVEL",
        "LUBRIFICANTE", "OFICINA", "FROTA", "MAQUINAS PESADAS", "MÁQUINAS PESADAS"
    ],
}


def viola_compliance(orgao_nome: str, unidade_nome: str, objeto: str) -> bool:
    texto = f"{orgao_nome} {unidade_nome} {objeto}".upper()
    return any(termo in texto for termo in TERMOS_EXCLUIDOS_COMPLIANCE)


def classificar_nicho(objeto: str) -> str:
    txt = objeto.upper()
    for nicho, palavras in NICHOS.items():
        if any(p in txt for p in palavras):
            return nicho
    return "Outros Bens & Serviços"


def gerar_resumo_executivo(item: dict[str, Any]) -> str:
    obj = (item.get("objetoCompra") or "").strip()
    obj_limpo = re.sub(r"\s+", " ", obj)
    if len(obj_limpo) > 190:
        obj_limpo = obj_limpo[:187].rsplit(" ", 1)[0] + "..."
    valor = item.get("valorTotalEstimado")
    valor_str = f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if valor else "Sigiloso / Não informado"
    srp = "Sim (Registro de Preços — entrega parcelada)" if item.get("srp") else "Compra direta / contrato padrão"
    return f"{obj_limpo} | Estimado: {valor_str} | {srp}."


def montar_link_pncp(item: dict[str, Any]) -> str:
    cnpj = (item.get("orgaoEntidade") or {}).get("cnpj", "")
    ano = item.get("anoCompra", "")
    seq = item.get("sequencialCompra", "")
    if cnpj and ano and seq:
        return f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{seq}"
    return "https://pncp.gov.br/app/editais"


def coletar_oportunidades(max_paginas_por_modalidade: int = 3) -> list[dict[str, Any]]:
    hoje = datetime.now()
    data_final = (hoje + timedelta(days=20)).strftime("%Y%m%d")
    # Modalidades: 6 = Pregão Eletrônico, 8 = Dispensa de Licitação (ótimo para PMEs e MEIs!)
    modalidades = [
        (6, "Pregão Eletrônico"),
        (8, "Dispensa de Licitação"),
    ]
    registros: list[dict[str, Any]] = []
    vistos: set[str] = set()

    session = requests.Session()
    session.headers.update({"Accept": "application/json", "User-Agent": "RadarPNCPExpress/1.0"})

    for cod_mod, nome_mod in modalidades:
        for pagina in range(1, max_paginas_por_modalidade + 1):
            params = {
                "dataFinal": data_final,
                "codigoModalidadeContratacao": cod_mod,
                "pagina": pagina,
                "tamanhoPagina": 10,
            }
            try:
                resp = session.get(API_PROPOSTAS, params=params, timeout=25)
                if resp.status_code != 200:
                    continue
                payload = resp.json()
                for raw in payload.get("data", []):
                    ctrl = raw.get("numeroControlePNCP") or ""
                    if not ctrl or ctrl in vistos:
                        continue

                    orgao = raw.get("orgaoEntidade") or {}
                    unidade = raw.get("unidadeOrgao") or {}
                    orgao_nome = orgao.get("razaoSocial") or "Órgão Público"
                    unidade_nome = unidade.get("nomeUnidade") or ""
                    objeto = (raw.get("objetoCompra") or "").strip()

                    if viola_compliance(orgao_nome, unidade_nome, objeto):
                        continue

                    # Filtrar encerramento futuro (ou hoje)
                    enc = raw.get("dataEncerramentoProposta") or ""
                    if enc:
                        try:
                            dt_enc = datetime.fromisoformat(enc[:19])
                            if dt_enc < hoje - timedelta(hours=2):
                                continue
                        except ValueError:
                            pass

                    vistos.add(ctrl)
                    nicho = classificar_nicho(objeto)
                    registros.append({
                        "id": ctrl,
                        "modalidade": raw.get("modalidadeNome") or nome_mod,
                        "orgao": orgao_nome,
                        "municipio": unidade.get("municipioNome") or "",
                        "uf": unidade.get("ufSigla") or "",
                        "nicho": nicho,
                        "objeto": re.sub(r"\s+", " ", objeto),
                        "resumo": gerar_resumo_executivo(raw),
                        "valor_estimado": raw.get("valorTotalEstimado") or 0,
                        "srp": bool(raw.get("srp")),
                        "encerramento": enc[:16].replace("T", " ") if enc else "Ver edital",
                        "publicacao": (raw.get("dataPublicacaoPncp") or "")[:10],
                        "link_pncp": montar_link_pncp(raw),
                    })
            except Exception as exc:
                print(f"[AVISO] Falha na modalidade {cod_mod} p.{pagina}: {exc}")

    # Ordena por encerramento mais próximo (urgência comercial)
    registros.sort(key=lambda x: (x["encerramento"] == "Ver edital", x["encerramento"]))
    return registros


def gerar_boletim_whatsapp(oportunidades: list[dict[str, Any]], nicho_alvo: str) -> str:
    filtradas = [o for o in oportunidades if o["nicho"] == nicho_alvo][:5]
    linhas = [
        f"🚨 *RADAR PNCP — Oportunidades Abertas ({nicho_alvo})*",
        f"📅 Atualizado em {datetime.now().strftime('%d/%m/%Y às %H:%M')}",
        "",
    ]
    if not filtradas:
        linhas.append("Nenhuma oportunidade aberta capturada nesta rodada para este nicho.")
    for idx, op in enumerate(filtradas, 1):
        val = f"R$ {op['valor_estimado']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if op["valor_estimado"] else "A consultar"
        linhas.extend([
            f"*{idx}. [{op['uf']}] {op['orgao']}*",
            f"• Modalidade: {op['modalidade']}",
            f"• Valor estimado: {val}",
            f"• Encerramento: {op['encerramento']}",
            f"• Objeto: {op['objeto'][:160]}{'...' if len(op['objeto']) > 160 else ''}",
            f"• Edital oficial: {op['link_pncp']}",
            "",
        ])
    linhas.append("— Enviado automaticamente pelo Radar PNCP Express.")
    return "\n".join(linhas)


def main() -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    BOLETIM_DIR.mkdir(parents=True, exist_ok=True)

    print("Consultando API oficial do PNCP...")
    oportunidades = coletar_oportunidades(max_paginas_por_modalidade=3)
    print(f"Total capturado (após filtro de compliance e prazo aberto): {len(oportunidades)}")

    por_nicho: dict[str, int] = {}
    for op in oportunidades:
        por_nicho[op["nicho"]] = por_nicho.get(op["nicho"], 0) + 1

    saida = {
        "atualizado_em": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "total_oportunidades": len(oportunidades),
        "resumo_nichos": por_nicho,
        "oportunidades": oportunidades,
    }
    payload_json = json.dumps(saida, ensure_ascii=False, indent=2)
    DATA_FILE.write_text(payload_json, encoding="utf-8")
    DOCS_DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DOCS_DATA_FILE.write_text(payload_json, encoding="utf-8")
    print(f"Salvo em {DATA_FILE} e {DOCS_DATA_FILE}")

    for nicho in ["TI & Informática", "Limpeza & Higiene", "Alimentos & Merenda", "Manutenção & Obras"]:
        slug = re.sub(r"[^a-z0-9]+", "_", nicho.lower()).strip("_")
        texto = gerar_boletim_whatsapp(oportunidades, nicho)
        (BOLETIM_DIR / f"boletim_{slug}.txt").write_text(texto, encoding="utf-8")
    print(f"Boletins prontos gerados em {BOLETIM_DIR}")


if __name__ == "__main__":
    main()
