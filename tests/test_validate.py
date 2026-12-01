from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from n8n_flows.validate import (
    REQUIREMENTS,
    main,
    validate_dir,
    validate_document,
    validate_file,
)

ROOT = Path(__file__).resolve().parent.parent
FLOWS = ROOT / "flows"


def load(name: str) -> dict:
    return json.loads((FLOWS / name).read_text(encoding="utf-8"))


@pytest.fixture(params=sorted(REQUIREMENTS))
def flow(request):
    return request.param, load(request.param)


def errors_for(doc: dict, filename: str | None = None) -> list[str]:
    return validate_document(doc, filename)


def node(doc: dict, name: str) -> dict:
    return next(item for item in doc["nodes"] if item["name"] == name)


def test_tres_fluxos_passam(flow):
    filename, doc = flow
    assert validate_document(doc, filename) == []


def test_validate_dir_aponta_os_tres():
    results = validate_dir(FLOWS)
    assert len(results) == 3
    assert all(result.ok for result in results)
    assert {result.path.name for result in results} == set(REQUIREMENTS)


def test_manifesto_cobre_todos_os_json():
    assert {path.name for path in FLOWS.glob("*.json")} == set(REQUIREMENTS)


def test_rejeita_raiz_que_nao_e_objeto():
    assert validate_document([]) == ["raiz do arquivo precisa ser um objeto JSON"]


def test_rejeita_chave_de_topo_desconhecida(flow):
    _, doc = flow
    doc["credenciais"] = {"token": "x"}
    assert any("topo desconhecida" in error for error in errors_for(doc))


def test_rejeita_sem_nome(flow):
    _, doc = flow
    doc.pop("name")
    assert any("'name' do fluxo ausente" in error for error in errors_for(doc))


def test_rejeita_fluxo_ativo(flow):
    _, doc = flow
    doc["active"] = True
    assert any("'active' precisa ser false" in error for error in errors_for(doc))


def test_rejeita_sem_nodes(flow):
    _, doc = flow
    doc["nodes"] = []
    assert any("'nodes'" in error for error in errors_for(doc))


def test_rejeita_sem_timezone(flow):
    _, doc = flow
    doc["settings"].pop("timezone")
    assert any("timezone ausente" in error for error in errors_for(doc))


def test_rejeita_timezone_invalido(flow):
    _, doc = flow
    doc["settings"]["timezone"] = "America/Atlantida"
    assert any("timezone inválido" in error for error in errors_for(doc))


def test_rejeita_nome_duplicado(flow):
    _, doc = flow
    duplicated = copy.deepcopy(doc["nodes"][0])
    duplicated["id"] = "00000000-0000-4000-8000-000000000000"
    doc["nodes"].append(duplicated)
    assert any("nome de nó duplicado" in error for error in errors_for(doc))


def test_rejeita_id_que_nao_e_uuid(flow):
    _, doc = flow
    doc["nodes"][0]["id"] = "no-1"
    assert any("'id' precisa ser UUID" in error for error in errors_for(doc))


def test_rejeita_id_repetido(flow):
    _, doc = flow
    doc["nodes"][1]["id"] = doc["nodes"][0]["id"]
    assert any("id de nó duplicado" in error for error in errors_for(doc))


def test_rejeita_tipo_nao_nativo(flow):
    _, doc = flow
    doc["nodes"][0]["type"] = "comunidade.custom"
    assert any("'type' inválido" in error for error in errors_for(doc))


def test_rejeita_typeversion_zero(flow):
    _, doc = flow
    doc["nodes"][0]["typeVersion"] = 0
    assert any("'typeVersion'" in error for error in errors_for(doc))


def test_rejeita_position_invalida(flow):
    _, doc = flow
    doc["nodes"][0]["position"] = [0]
    assert any("'position'" in error for error in errors_for(doc))


def test_rejeita_credencial_no_no(flow):
    _, doc = flow
    doc["nodes"][-1]["credentials"] = {"gmailOAuth2": {"id": "123", "name": "conta"}}
    assert any("credencial embutida" in error for error in errors_for(doc))


def test_rejeita_token_literal_no_header():
    doc = load("03-relatorio-diario.json")
    headers = (
        doc["nodes"][1]["parameters"]["headerParameters"]["parameters"]
    )
    for header in headers:
        if header.get("name") == "Authorization":
            header["value"] = "Bearer 9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c"
    assert any("token com cara de real" in error for error in errors_for(doc))


def test_rejeita_campo_sensivel_literal(flow):
    _, doc = flow
    doc["nodes"][0]["parameters"]["apiKey"] = "chave-em-texto-puro"
    assert any("campo sensível" in error for error in errors_for(doc))


def test_aceita_campo_sensivel_com_expressao(flow):
    _, doc = flow
    doc["nodes"][0]["parameters"]["apiKey"] = "={{ $env.LEADS_API_KEY }}"
    assert errors_for(doc) == []


def test_rejeita_conexao_para_no_inexistente(flow):
    filename, doc = flow
    source = next(iter(doc["connections"]))
    doc["connections"][source]["main"][0][0]["node"] = "Nó Fantasma"
    assert any("nó inexistente" in error for error in errors_for(doc, filename))


def test_rejeita_conexao_de_no_inexistente(flow):
    _, doc = flow
    doc["connections"]["Nó Fantasma"] = {"main": [[]]}
    assert any("parte de nó inexistente" in error for error in errors_for(doc))


def test_rejeita_no_orfao(flow):
    _, doc = flow
    doc["nodes"].append(
        {
            "parameters": {},
            "id": "00000000-0000-4000-8000-000000000001",
            "name": "No Solto",
            "type": "n8n-nodes-base.noOp",
            "typeVersion": 1,
            "position": [0, 400],
        }
    )
    assert any("sem caminho a partir do gatilho" in error for error in errors_for(doc))


def test_rejeita_webhook_sem_path():
    doc = load("01-whatsapp-lead-sheets.json")
    webhook = next(
        item for item in doc["nodes"] if item["type"] == "n8n-nodes-base.webhook"
    )
    webhook["parameters"].pop("path", None)
    assert any("webhook sem" in error for error in errors_for(doc))


def test_rejeita_webhook_com_metodo_invalido():
    doc = load("01-whatsapp-lead-sheets.json")
    webhook = next(
        item for item in doc["nodes"] if item["type"] == "n8n-nodes-base.webhook"
    )
    webhook["parameters"]["httpMethod"] = "FETCH"
    assert any("método HTTP inválido" in error for error in errors_for(doc))


def test_rejeita_dois_webhooks_com_mesmo_path():
    doc = load("01-whatsapp-lead-sheets.json")
    webhook = next(
        item for item in doc["nodes"] if item["type"] == "n8n-nodes-base.webhook"
    )
    clone = copy.deepcopy(webhook)
    clone["name"] = "Webhook Cópia"
    clone["id"] = "00000000-0000-4000-8000-000000000002"
    doc["nodes"].append(clone)
    assert any("path de webhook duplicado" in error for error in errors_for(doc))


def test_rejeita_schedule_sem_regra():
    doc = load("03-relatorio-diario.json")
    schedule = next(
        item for item in doc["nodes"] if item["type"] == "n8n-nodes-base.scheduleTrigger"
    )
    schedule["parameters"] = {}
    assert any("rule.interval" in error for error in errors_for(doc))


def test_rejeita_hora_fora_da_faixa():
    doc = load("03-relatorio-diario.json")
    schedule = next(
        item for item in doc["nodes"] if item["type"] == "n8n-nodes-base.scheduleTrigger"
    )
    schedule["parameters"]["rule"]["interval"][0]["triggerAtHour"] = 25
    assert any("triggerAtHour" in error for error in errors_for(doc))


def test_rejeita_expressao_desbalanceada(flow):
    _, doc = flow
    doc["nodes"][0]["parameters"]["path"] = "x{{ $now"
    assert any("desbalanceada" in error for error in errors_for(doc))


def test_rejeita_expressao_com_no_inexistente(flow):
    _, doc = flow
    doc["nodes"][-1]["parameters"]["valor"] = "={{ $node[\"Nada\"] .json.x }}"
    assert any("referencia nó inexistente" in error for error in errors_for(doc))


def test_rejeita_fluxo_sem_requisito(tmp_path):
    (tmp_path / "04-novo.json").write_text(
        (FLOWS / "03-relatorio-diario.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    results = validate_dir(tmp_path)
    assert any(
        "sem requisito declarado" in error for result in results for error in result.errors
    )


def test_rejeita_fluxo_declarado_ausente(tmp_path):
    results = validate_dir(tmp_path)
    missing = [result for result in results if "não existe" in " ".join(result.errors)]
    assert len(missing) == len(REQUIREMENTS)


def test_rejeita_requisito_de_tipo_ausente():
    doc = load("01-whatsapp-lead-sheets.json")
    doc["nodes"] = [
        item for item in doc["nodes"] if item["type"] != "n8n-nodes-base.googleSheets"
    ]
    doc["connections"].pop("Grava Lead na Planilha")
    doc["connections"]["IF Tem Telefone"]["main"][0][0]["node"] = "Responde 200"
    doc["nodes"] = [
        item
        for item in doc["nodes"]
        if item["name"] != "Grava Lead na Planilha"
    ]
    errors = errors_for(doc, "01-whatsapp-lead-sheets.json")
    assert any("falta nó obrigatório" in error for error in errors)


def test_rejeita_requisito_de_aresta_ausente():
    doc = load("02-pedido-pago-email-crm.json")
    doc["connections"]["Email Cliente"]["main"] = [
        [{"node": "Avisa Time no Slack", "type": "main", "index": 0}]
    ]
    doc["connections"].pop("Cria Negocio no CRM")
    doc["nodes"] = [
        item for item in doc["nodes"] if item["name"] != "Cria Negocio no CRM"
    ]
    errors = errors_for(doc, "02-pedido-pago-email-crm.json")
    assert any("falta nó obrigatório" in error for error in errors)
    assert any("falta ligação obrigatória" in error for error in errors)


def test_arquivo_com_json_invalido(tmp_path):
    broken = tmp_path / "quebrado.json"
    broken.write_text("{nao-e-json", encoding="utf-8")
    result = validate_file(broken)
    assert result.ok is False
    assert "JSON inválido" in result.errors[0]


def test_cli_sucesso(capsys):
    code = main([str(FLOWS)])
    out = capsys.readouterr().out
    assert code == 0
    assert "3 arquivo(s), 0 com erro" in out
    assert out.count("ok     ") == 3


def test_cli_falha_com_codigo_1(tmp_path, capsys):
    (tmp_path / "01-whatsapp-lead-sheets.json").write_text("{}", encoding="utf-8")
    code = main([str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 1
    assert "falha" in out
    assert "com erro" in out


def test_cli_json(capsys):
    code = main([str(FLOWS), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert len(payload["files"]) == 3
    assert all(item["ok"] and item["errors"] == [] for item in payload["files"])
