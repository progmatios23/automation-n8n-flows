"""Valida workflows do n8n antes de importar ou de subir para o Git.

Checa o que quebra importacao e o que vaza segredo:

- JSON valido, chaves de topo conhecidas, `name`/`nodes`/`connections`;
- cada no tem `id` UUID unico, `name` unico, `type`, `typeVersion` e `position`;
- toda conexao aponta para no existente e nenhum no fica orfao;
- webhook tem `path` unico e metodo HTTP valido;
- Schedule Trigger tem regra com intervalo;
- nenhuma credencial embutida, nenhum token literal, expressao balanceada;
- requisitos de cada fluxo (tipos e arestas) declarados em `REQUIREMENTS`.

Uso:

    python -m n8n_flows.validate            # valida ./flows
    python -m n8n_flows.validate flows/ --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FLOWS_DIR = Path(__file__).resolve().parent.parent / "flows"

ALLOWED_TOP_LEVEL = {
    "name",
    "nodes",
    "connections",
    "active",
    "settings",
    "pinData",
    "meta",
    "tags",
    "versionId",
    "id",
}

TRIGGER_TYPES = {
    "n8n-nodes-base.webhook",
    "n8n-nodes-base.scheduleTrigger",
    "n8n-nodes-base.manualTrigger",
    "n8n-nodes-base.formTrigger",
}

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I
)
PATH_RE = re.compile(r"^[a-z0-9][a-z0-9/_-]*$")
NODE_REF_RE = re.compile(r"\$node\[\s*[\"']([^\"']+)[\"']\s*\]")

SENSITIVE_KEYS = {
    "password",
    "passwd",
    "secret",
    "clientsecret",
    "client_secret",
    "token",
    "accesstoken",
    "access_token",
    "refreshtoken",
    "refresh_token",
    "apikey",
    "api_key",
    "apiKey".lower(),
    "authorization",
}

SECRET_VALUE_RE = re.compile(
    r"("
    r"Bearer\s+[A-Za-z0-9._~+/=-]{20,}"
    r"|sk-[A-Za-z0-9_-]{16,}"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|nvapi-[A-Za-z0-9_-]{20,}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|AQ\.[A-Za-z0-9_-]{20,}"
    r")"
)

WEBHOOK_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}
SCHEDULE_FIELDS = {"seconds", "minutes", "hours", "days", "weeks", "months"}


@dataclass(frozen=True)
class FlowRequirement:
    """O que um fluxo precisa entregar para ser aceito."""

    types: tuple[str, ...] = ()
    edges: tuple[tuple[str, str], ...] = ()


REQUIREMENTS: dict[str, FlowRequirement] = {
    "01-whatsapp-lead-sheets.json": FlowRequirement(
        types=(
            "n8n-nodes-base.webhook",
            "n8n-nodes-base.code",
            "n8n-nodes-base.if",
            "n8n-nodes-base.googleSheets",
            "n8n-nodes-base.respondToWebhook",
        ),
        edges=(
            ("n8n-nodes-base.webhook", "n8n-nodes-base.code"),
            ("n8n-nodes-base.code", "n8n-nodes-base.if"),
            ("n8n-nodes-base.if", "n8n-nodes-base.googleSheets"),
            ("n8n-nodes-base.googleSheets", "n8n-nodes-base.respondToWebhook"),
        ),
    ),
    "02-pedido-pago-email-crm.json": FlowRequirement(
        types=(
            "n8n-nodes-base.webhook",
            "n8n-nodes-base.code",
            "n8n-nodes-base.if",
            "n8n-nodes-base.gmail",
            "n8n-nodes-base.httpRequest",
            "n8n-nodes-base.slack",
        ),
        edges=(
            ("n8n-nodes-base.webhook", "n8n-nodes-base.code"),
            ("n8n-nodes-base.code", "n8n-nodes-base.if"),
            ("n8n-nodes-base.if", "n8n-nodes-base.gmail"),
            ("n8n-nodes-base.gmail", "n8n-nodes-base.httpRequest"),
            ("n8n-nodes-base.httpRequest", "n8n-nodes-base.slack"),
        ),
    ),
    "03-relatorio-diario.json": FlowRequirement(
        types=(
            "n8n-nodes-base.scheduleTrigger",
            "n8n-nodes-base.httpRequest",
            "n8n-nodes-base.code",
            "n8n-nodes-base.googleSheets",
            "n8n-nodes-base.gmail",
        ),
        edges=(
            ("n8n-nodes-base.scheduleTrigger", "n8n-nodes-base.httpRequest"),
            ("n8n-nodes-base.httpRequest", "n8n-nodes-base.code"),
            ("n8n-nodes-base.code", "n8n-nodes-base.googleSheets"),
            ("n8n-nodes-base.googleSheets", "n8n-nodes-base.gmail"),
        ),
    ),
}


@dataclass
class Result:
    path: Path
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _walk(value: object, path: str = ""):
    """Percorre dicionarios e listas devolvendo (caminho, chave, valor)."""
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            yield here, str(key), item
            yield from _walk(item, here)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            here = f"{path}[{index}]"
            yield from _walk(item, here)


def _check_secrets(doc: dict, errors: list[str]) -> None:
    if "credentials" in doc:
        errors.append("credencial embutida no nó (remova 'credentials' antes de commitar)")

    for _, key, value in _walk(doc):
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text:
            continue
        lowered = key.lower()
        if lowered in SENSITIVE_KEYS and "{{" not in text:
            errors.append(f"valor literal em campo sensível '{key}' (use $env ou credencial)")
        match = SECRET_VALUE_RE.search(text)
        if match:
            errors.append(f"token com cara de real em '{key}': {match.group(1)[:12]}...")


def _check_node(node: object, index: int, errors: list[str], seen: dict[str, str]) -> None:
    if not isinstance(node, dict):
        errors.append(f"nó #{index} não é objeto")
        return

    name = node.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append(f"nó #{index} sem 'name'")
        name = f"#{index}"
    elif name.lower() in seen:
        errors.append(f"nome de nó duplicado: {name}")
    else:
        seen[name.lower()] = name

    node_id = node.get("id")
    if not isinstance(node_id, str) or not UUID_RE.match(node_id):
        errors.append(f"{name}: 'id' precisa ser UUID, veio {node_id!r}")

    node_type = node.get("type")
    if not isinstance(node_type, str) or not node_type.startswith(("n8n-nodes-base.", "@n8n/")):
        errors.append(f"{name}: 'type' inválido ({node_type!r})")

    version = node.get("typeVersion")
    if not _is_number(version) or float(version) <= 0:
        errors.append(f"{name}: 'typeVersion' precisa ser número > 0")

    position = node.get("position")
    if (
        not isinstance(position, list)
        or len(position) != 2
        or not all(_is_number(value) for value in position)
    ):
        errors.append(f"{name}: 'position' precisa ser [x, y] numérico")

    if not isinstance(node.get("parameters", {}), dict):
        errors.append(f"{name}: 'parameters' precisa ser objeto")
    if "credentials" in node:
        errors.append(f"{name}: credencial embutida (remova 'credentials')")


def _check_webhook(node: dict, errors: list[str], paths: dict[str, str]) -> None:
    name = node.get("name", "?")
    parameters = node.get("parameters") or {}
    path = parameters.get("path")
    if not isinstance(path, str) or not path.strip():
        errors.append(f"{name}: webhook sem 'parameters.path'")
        return
    if path in paths:
        errors.append(f"path de webhook duplicado: {path} (nós {paths[path]} e {name})")
    else:
        paths[path] = str(name)
    if not PATH_RE.match(path):
        errors.append(f"{name}: path '{path}' deve ser minúsculo, sem espaço")
    method = str(parameters.get("httpMethod", "GET")).upper()
    if method not in WEBHOOK_METHODS:
        errors.append(f"{name}: método HTTP inválido: {method}")


def _check_schedule(node: dict, errors: list[str]) -> None:
    name = node.get("name", "?")
    rule = (node.get("parameters") or {}).get("rule")
    intervals = (rule or {}).get("interval") if isinstance(rule, dict) else None
    if not isinstance(intervals, list) or not intervals:
        errors.append(f"{name}: scheduleTrigger sem 'rule.interval'")
        return
    for interval in intervals:
        if not isinstance(interval, dict):
            errors.append(f"{name}: intervalo de agendamento inválido")
            continue
        field_name = str(interval.get("field", "")).lower()
        if field_name not in SCHEDULE_FIELDS:
            errors.append(f"{name}: campo de intervalo inválido: {field_name!r}")
        hour = interval.get("triggerAtHour")
        minute = interval.get("triggerAtMinute")
        if hour is not None and (not _is_number(hour) or not 0 <= int(hour) <= 23):
            errors.append(f"{name}: triggerAtHour fora de 0..23")
        if minute is not None and (not _is_number(minute) or not 0 <= int(minute) <= 59):
            errors.append(f"{name}: triggerAtMinute fora de 0..59")


def _check_connections(doc: dict, nodes: dict[str, dict], errors: list[str]) -> list[tuple[str, str]]:
    connections = doc.get("connections")
    if not isinstance(connections, dict):
        errors.append("'connections' precisa ser objeto")
        return []

    edges: list[tuple[str, str]] = []
    for source, payload in connections.items():
        if source not in nodes:
            errors.append(f"conexão parte de nó inexistente: {source}")
        if not isinstance(payload, dict):
            errors.append(f"conexão de {source} sem objeto 'main'")
            continue
        branches = payload.get("main")
        if not isinstance(branches, list):
            errors.append(f"conexão de {source} sem 'main'")
            continue
        for branch in branches:
            if not isinstance(branch, list):
                errors.append(f"conexão de {source}: ramo 'main' precisa ser lista")
                continue
            for link in branch:
                if not isinstance(link, dict):
                    errors.append(f"conexão de {source}: elo precisa ser objeto")
                    continue
                target = link.get("node")
                if not isinstance(target, str):
                    errors.append(f"conexão de {source}: elo sem 'node'")
                    continue
                if target not in nodes:
                    errors.append(f"conexão aponta para nó inexistente: {source} -> {target}")
                    continue
                if link.get("type") != "main":
                    errors.append(f"{source} -> {target}: tipo de conexão inválido")
                index = link.get("index")
                if not _is_number(index) or int(index) < 0:
                    errors.append(f"{source} -> {target}: 'index' inválido")
                edges.append((source, target))
    return edges


def _check_expressions(doc: dict, node_names: set[str], errors: list[str]) -> None:
    for path, key, value in _walk(doc):
        if not isinstance(value, str):
            continue
        if value.count("{{") != value.count("}}"):
            errors.append(f"expressão desbalanceada em {path}")
        for ref in NODE_REF_RE.findall(value):
            if ref not in node_names:
                errors.append(f"expressão referencia nó inexistente: {ref} ({path})")


def _check_reachability(nodes: dict[str, dict], edges: list[tuple[str, str]], errors: list[str]) -> None:
    triggers = [name for name, node in nodes.items() if node.get("type") in TRIGGER_TYPES]
    if not triggers:
        errors.append("nenhum nó de gatilho (webhook, scheduleTrigger, manualTrigger)")
        return

    adjacency: dict[str, set[str]] = {name: set() for name in nodes}
    for source, target in edges:
        if source in adjacency:
            adjacency[source].add(target)

    reached: set[str] = set()
    stack = list(triggers)
    while stack:
        current = stack.pop()
        if current in reached:
            continue
        reached.add(current)
        stack.extend(adjacency.get(current, ()))

    orphans = sorted(set(nodes) - reached)
    if orphans:
        errors.append("nós sem caminho a partir do gatilho: " + ", ".join(orphans))


def _check_requirement(
    filename: str, by_type: dict[str, int], by_edge: set[tuple[str, str]], errors: list[str]
) -> None:
    requirement = REQUIREMENTS.get(filename)
    if requirement is None:
        return
    for node_type in requirement.types:
        if by_type.get(node_type, 0) == 0:
            errors.append(f"falta nó obrigatório do tipo {node_type}")
    for source_type, target_type in requirement.edges:
        if (source_type, target_type) not in by_edge:
            errors.append(
                "falta ligação obrigatória "
                f"{source_type.split('.')[-1]} -> {target_type.split('.')[-1]}"
            )


def validate_document(doc: object, filename: str | None = None) -> list[str]:
    """Devolve a lista de erros. Lista vazia = workflow aceito."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["raiz do arquivo precisa ser um objeto JSON"]

    unknown = sorted(set(doc) - ALLOWED_TOP_LEVEL)
    if unknown:
        errors.append("chave de topo desconhecida: " + ", ".join(unknown))

    if not isinstance(doc.get("name"), str) or not doc["name"].strip():
        errors.append("'name' do fluxo ausente ou vazio")

    if doc.get("active") is not False:
        errors.append("'active' precisa ser false: importar não deve disparar execução")

    settings = doc.get("settings")
    if not isinstance(settings, dict):
        errors.append("'settings' ausente")
    else:
        timezone = settings.get("timezone")
        if not isinstance(timezone, str) or not timezone:
            errors.append("settings.timezone ausente (fuso explícito para Schedule Trigger)")
        else:
            try:
                ZoneInfo(timezone)
            except (ZoneInfoNotFoundError, ValueError):
                errors.append(f"settings.timezone inválido: {timezone}")

    nodes_list = doc.get("nodes")
    if not isinstance(nodes_list, list) or not nodes_list:
        errors.append("'nodes' precisa ser lista com pelo menos um nó")
        return errors

    nodes: dict[str, dict] = {}
    seen_names: dict[str, str] = {}
    seen_ids: set[str] = set()
    webhook_paths: dict[str, str] = {}

    for index, node in enumerate(nodes_list):
        _check_node(node, index, errors, seen_names)
        if not isinstance(node, dict):
            continue
        if isinstance(node.get("name"), str):
            nodes[node["name"]] = node
        if isinstance(node.get("id"), str):
            if node["id"] in seen_ids:
                errors.append(f"id de nó duplicado: {node['id']}")
            seen_ids.add(node["id"])
        node_type = node.get("type")
        if node_type == "n8n-nodes-base.webhook":
            _check_webhook(node, errors, webhook_paths)
        elif node_type == "n8n-nodes-base.scheduleTrigger":
            _check_schedule(node, errors)

    edges = _check_connections(doc, nodes, errors)
    _check_reachability(nodes, edges, errors)
    _check_expressions(doc, set(nodes), errors)
    _check_secrets(doc, errors)

    by_type: dict[str, int] = {}
    node_by_name = {name: node.get("type") for name, node in nodes.items()}
    for node_type in node_by_name.values():
        if isinstance(node_type, str):
            by_type[node_type] = by_type.get(node_type, 0) + 1
    by_edge = {
        (str(node_by_name.get(source)), str(node_by_name.get(target)))
        for source, target in edges
    }
    if filename:
        _check_requirement(filename, by_type, by_edge, errors)

    return errors


def validate_file(path: str | Path) -> Result:
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return Result(path, [f"não foi possível ler: {exc}"])
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        return Result(path, [f"JSON inválido: linha {exc.lineno}, coluna {exc.colno}: {exc.msg}"])
    return Result(path, validate_document(doc, path.name))


def validate_dir(directory: str | Path = FLOWS_DIR) -> list[Result]:
    directory = Path(directory)
    files = sorted(directory.glob("*.json"))
    results = [validate_file(path) for path in files]

    present = {path.name for path in files}
    for missing in sorted(set(REQUIREMENTS) - present):
        results.append(Result(directory / missing, [f"fluxo declarado em REQUIREMENTS não existe"]))
    for extra in sorted(present - set(REQUIREMENTS)):
        results.append(Result(directory / extra, ["fluxo sem requisito declarado em REQUIREMENTS"]))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m n8n_flows.validate",
        description="Valida workflows n8n: estrutura, conexões, segredo e requisitos",
    )
    parser.add_argument("targets", nargs="*", help="arquivos ou pastas (padrão: flows/)")
    parser.add_argument("--json", action="store_true", help="relatório em JSON")
    args = parser.parse_args(argv)

    targets = args.targets or [str(FLOWS_DIR)]
    results: list[Result] = []
    for target in targets:
        path = Path(target)
        if path.is_dir():
            results.extend(validate_dir(path))
        else:
            results.append(validate_file(path))

    if args.json:
        print(
            json.dumps(
                {
                    "ok": all(result.ok for result in results),
                    "files": [
                        {
                            "file": str(result.path),
                            "ok": result.ok,
                            "errors": result.errors,
                        }
                        for result in results
                    ],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for result in results:
            if result.ok:
                print(f"ok     {result.path}")
            else:
                print(f"falha  {result.path}")
                for error in result.errors:
                    print(f"       - {error}")
        failed = sum(1 for result in results if not result.ok)
        print(f"\n{len(results)} arquivo(s), {failed} com erro")

    return 0 if all(result.ok for result in results) else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
