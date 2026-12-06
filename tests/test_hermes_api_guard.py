import sys
import types
import pytest

from deskrpg_plugin import _hermes_api


def _install(monkeypatch, missing=(), skip_modules=()):
    """`SPEC` + `OPTIONAL_SPEC` 의 모든 모듈을 가짜로 깐다.

    `missing` 에 든 이름만 그 모듈에서 빠뜨린다. `skip_modules` 에 든 모듈 경로는
    `sys.modules` 에 `None` 을 박아 **import 자체가 ImportError 로 죽게** 만든다 —
    모듈이 없는 구버전 Hermes 를 흉내 내는 것이다.

    가짜를 넣지 않고 넘어가기만 하면 안 된다. 실제 Hermes 가 설치된 환경(CI 의
    integration 잡)에서는 `import_module` 이 진짜 모듈을 찾아버리고, 앞선 테스트가
    이미 import 해 뒀다면 캐시에서 그대로 나온다. 그러면 "모듈이 없을 때" 를
    검증한다는 이 테스트가 조용히 반대를 통과시킨다 — 실제로 CI 에서 그렇게 깨졌다.
    """
    for pkg in ("hermes_cli", "cron", "gateway", "gateway.platforms", "persistence", "persistence.conversation",
                "tools", "tools.mcp", "tools.connectors", "agent", "tui_gateway"):
        monkeypatch.setitem(sys.modules, pkg, types.ModuleType(pkg))
    made = {}  # 한 모듈이 SPEC 과 OPTIONAL_SPEC 에 함께 나오면(hermes_constants) 같은 가짜에 더한다
    for module_path, names in (*_hermes_api.SPEC, *_hermes_api.OPTIONAL_SPEC):
        if module_path in skip_modules:
            monkeypatch.setitem(sys.modules, module_path, None)
            continue
        mod = made.setdefault(module_path, types.ModuleType(module_path))
        for name, _flat in _hermes_api._pairs(names):  # 별칭 쌍이면 모듈에는 원래 이름으로 있다
            if name not in missing:
                setattr(mod, name, lambda *a, **k: None)
        monkeypatch.setitem(sys.modules, module_path, mod)
    for module_path, _names in getattr(_hermes_api, "OPTIONAL_FALLBACKS", ()):
        if module_path in skip_modules or module_path not in made:
            monkeypatch.setitem(sys.modules, module_path, None)


def test_모든_심볼이_있으면_로드된다(monkeypatch):
    _install(monkeypatch)
    api = _hermes_api.load()
    for name in _hermes_api.REQUIRED:
        assert getattr(api, name) is not None


def test_REQUIRED_는_SPEC_의_모든_이름이다():
    assert set(_hermes_api.REQUIRED) == {n for _m, names in _hermes_api.SPEC for _s, n in _hermes_api._pairs(names)}
    assert len(_hermes_api.REQUIRED) == len(set(_hermes_api.REQUIRED))


def test_required_names_are_never_hermes_private():
    # Hermes documents only its public surface as a plugin contract; an underscore name can move in any release,
    # and a missing SPEC name stops the whole plugin from loading. Internals go to OPTIONAL_SPEC.
    private = [name for _m, names in _hermes_api.SPEC for src, _dst in _hermes_api._pairs(names) if src.startswith("_")]
    assert private == []


def test_optional_internal_probes_can_be_missing(monkeypatch):
    _install(monkeypatch, missing=("_terminate_reclaimed_worker",))
    api = _hermes_api.load()
    assert api._terminate_reclaimed_worker is None


def test_심볼이_하나라도_없으면_던진다(monkeypatch):
    # 반쯤 동작하는 상태를 만들지 않는다 — 목록은 되는데 삭제만 조용히 실패하는 식.
    _install(monkeypatch, missing=("delete_profile",))
    with pytest.raises(_hermes_api.MissingHermesApi) as excinfo:
        _hermes_api.load()
    assert "delete_profile" in str(excinfo.value)


@pytest.mark.parametrize("name", [
    "create_task",          # hermes_cli.kanban_db
    "connect_closing",      # hermes_cli.kanban_db_connect
    "dispatch_once",        # hermes_cli.kanban_db_dispatch
    "edit_task",            # hermes_cli.kanban_db (public verb that replaced direct SQL)
    "get_timezone",         # hermes_time
    "list_jobs",            # cron.jobs
    "CATALOG",              # cron.blueprint_catalog
    "MAX_REQUEST_BYTES",    # gateway.platforms.api_server
    "SessionDB",            # hermes_state
])
def test_새_심볼이_하나라도_없어도_던진다(monkeypatch, name):
    # 0.6.0 이 더한 심볼도 같은 규칙이다 — 프로필은 되는데 칸반만 500 을 내는 상태를 막는다.
    _install(monkeypatch, missing=(name,))
    with pytest.raises(_hermes_api.MissingHermesApi) as excinfo:
        _hermes_api.load()
    assert name in str(excinfo.value)


def test_새_모듈이_아예_없으면_던진다(monkeypatch):
    _install(monkeypatch)
    monkeypatch.setitem(sys.modules, "cron.jobs", None)
    with pytest.raises(_hermes_api.MissingHermesApi) as excinfo:
        _hermes_api.load()
    assert "cron.jobs" in str(excinfo.value)


def test_hermes_가_아예_없으면_던진다(monkeypatch):
    # 실제 Hermes 가 설치된 venv 에서(통합 테스트가 같은 프로세스에서 먼저 돌았을 때) `hermes_cli.profiles`
    # 가 이미 sys.modules 에 캐시돼 있으면 부모를 None 으로 둬도 `import_module` 이 캐시를 그대로 돌려준다.
    # 캐시를 걷어내야 "Hermes 없음" 이 진짜로 재현된다 — 가짜 venv 에서는 걷어낼 것이 없어 같은 결과다.
    for key in list(sys.modules):
        if key == "hermes_cli" or key.startswith("hermes_cli."):
            monkeypatch.delitem(sys.modules, key)
    monkeypatch.setitem(sys.modules, "hermes_cli", None)
    with pytest.raises(_hermes_api.MissingHermesApi):
        _hermes_api.load()


def test_선택_심볼이_빠져도_로드된다(monkeypatch):
    _install(monkeypatch, missing=("create_swarm",))
    api = _hermes_api.load()
    assert api.create_swarm is None
    # 필수 심볼은 그대로 살아 있다 — 스웜 하나 때문에 칸반이 죽지 않는다.
    for name in _hermes_api.REQUIRED:
        assert getattr(api, name) is not None


def test_선택_모듈이_통째로_없어도_로드된다(monkeypatch):
    # 필수 모듈(hermes_constants)에 붙은 선택 심볼은 모듈째 빠질 수 없다 — 그 심볼만 뺀다.
    required_modules = {module for module, _names in _hermes_api.SPEC}
    optional_only = tuple(m for m, _n in _hermes_api.OPTIONAL_SPEC if m not in required_modules)
    optional_names = tuple(
        n for m, names in _hermes_api.OPTIONAL_SPEC if m in required_modules for n, _f in _hermes_api._pairs(names)
    )
    _install(monkeypatch, skip_modules=optional_only, missing=optional_names)
    api = _hermes_api.load()
    for name in _hermes_api.OPTIONAL:
        assert getattr(api, name) is None
    for name in _hermes_api.REQUIRED:
        assert getattr(api, name) is not None


def test_필수_심볼이_빠지면_여전히_실패한다(monkeypatch):
    _install(monkeypatch, missing=("create_task",))
    with pytest.raises(_hermes_api.MissingHermesApi):
        _hermes_api.load()


def test_v023_mcp_runtime_fallback_resolves_when_legacy_modules_missing(monkeypatch):
    _install(monkeypatch, skip_modules=("tools.mcp_tool_loop", "tools.mcp_tool_lifecycle", "hermes_cli.mcp_catalog"))
    monkeypatch.delitem(sys.modules, "gateway.run", raising=False)
    runtime = types.ModuleType("tools.mcp.runtime")
    ensure_fn = lambda: "ensure"
    run_fn = lambda coro, timeout=30: "run"
    stop_fn = lambda: True
    shutdown_fn = lambda *, scope=None, names=None, timeout=15.0: None
    runtime._ensure_mcp_loop = ensure_fn
    runtime._run_on_mcp_loop = run_fn
    runtime._stop_mcp_loop_if_idle = stop_fn
    runtime.shutdown_mcp_servers = shutdown_fn
    monkeypatch.setitem(sys.modules, "tools.mcp.runtime", runtime)

    api = _hermes_api.load()
    assert api._ensure_mcp_loop is ensure_fn
    assert api._run_on_mcp_loop is run_fn
    assert api._stop_mcp_loop_if_idle is stop_fn
    assert api.shutdown_mcp_servers is shutdown_fn
    assert api.mcp_list_catalog is None
    assert api.mcp_get_catalog_entry is None
    assert api.mcp_card_install_config is None
    # PLUGIN-INV-4: gateway.run must remain lazily imported until _profile_runtime_scope is entered.
    assert "gateway.run" not in sys.modules


def test_v023_public_skill_helpers_fallback_when_private_names_missing(monkeypatch):
    _install(monkeypatch, missing=("_find_all_skills", "_sort_skills", "_read_skill_name"))
    find_fn = lambda *, skip_disabled=False: []
    sort_fn = lambda rows: rows
    read_fn = lambda skill_md, fallback="": fallback
    sys.modules["tools.skills_tool"].find_all_skills = find_fn
    sys.modules["tools.skills_tool"].sort_skills = sort_fn
    sys.modules["tools.skill_usage"].read_skill_name = read_fn

    api = _hermes_api.load()
    assert api._find_all_skills is find_fn
    assert api._sort_skills is sort_fn
    assert api._read_skill_name is read_fn


def test_legacy_symbols_take_precedence_over_v023_fallbacks(monkeypatch):
    _install(monkeypatch)
    legacy_ensure = lambda: "legacy_ensure"
    legacy_find = lambda *, skip_disabled=False: ["legacy"]
    legacy_read = lambda skill_md, fallback="": "legacy"
    sys.modules["tools.mcp_tool_loop"]._ensure_mcp_loop = legacy_ensure
    sys.modules["tools.skills_tool"]._find_all_skills = legacy_find
    sys.modules["tools.skill_usage"]._read_skill_name = legacy_read

    runtime = types.ModuleType("tools.mcp.runtime")
    runtime._ensure_mcp_loop = lambda: "new_ensure"
    runtime._run_on_mcp_loop = lambda *a, **k: None
    runtime._stop_mcp_loop_if_idle = lambda: False
    runtime.shutdown_mcp_servers = lambda **k: None
    monkeypatch.setitem(sys.modules, "tools.mcp.runtime", runtime)
    sys.modules["tools.skills_tool"].find_all_skills = lambda *, skip_disabled=False: ["new"]
    sys.modules["tools.skill_usage"].read_skill_name = lambda skill_md, fallback="": "new"

    api = _hermes_api.load()
    assert api._ensure_mcp_loop is legacy_ensure
    assert api._find_all_skills is legacy_find
    assert api._read_skill_name is legacy_read


def test_get_secret_source_values_is_optional_from_env_loader(monkeypatch):
    _install(monkeypatch)
    fn = lambda home: {}
    sys.modules["hermes_cli.env_loader"].get_secret_source_values = fn
    api = _hermes_api.load()
    assert api.get_secret_source_values is fn

    _install(monkeypatch, missing=("get_secret_source_values",))
    api_missing = _hermes_api.load()
    assert api_missing.get_secret_source_values is None
