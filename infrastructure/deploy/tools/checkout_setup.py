"""Set up hooks and the scoped worktree using local Git operations."""
from pathlib import Path

from layout import COMMON


def install_hook(repo: Path, git):
    """Хук берётся прямо из infrastructure\\deploy\\tools\\hooks через core.hooksPath: тогда он обновляется
    слиянием main и не требует копии в .git, которая на POSIX молча не запускалась бы без
    бита исполнения.

    Путь кладём в конфиг ЭТОЙ рабочей копии (config.worktree), а не в общий: репозиторий
    один на все чат-проекты, копий у него много, а .git/config у них общий - абсолютный путь
    к хукам одной копии сломал бы коммиты соседней, как только её папку удалят."""
    hooks = repo / "infrastructure" / "deploy" / "tools" / "hooks"
    src = hooks / "pre-commit"
    if not src.exists():
        return
    want = str(hooks)
    scope = "--worktree"
    if git("config", "extensions.worktreeConfig", check=False).stdout.strip() != "true":
        git("config", "extensions.worktreeConfig", "true", check=False)
    if git("config", "--worktree", "core.hooksPath", want, check=False).returncode != 0:
        scope = "--local"           # старый git без config.worktree: тогда как раньше
        if git("config", "--local", "core.hooksPath", check=False).stdout.strip() != want:
            git("config", "--local", "core.hooksPath", want)
    if scope == "--worktree":
        git("config", "--local", "--unset", "core.hooksPath", check=False)
    git_dir = Path(git("rev-parse", "--git-common-dir").stdout.strip())
    if not git_dir.is_absolute():
        git_dir = repo / git_dir
    old = git_dir / "hooks" / "pre-commit"
    if not old.exists():
        return
    # Копию прежней схемы убираем, но только если это ДЕЙСТВИТЕЛЬНО наш хук - текущий или
    # любой из прежних коммитов; чужой хук, положенный руками, не трогаем.
    ours = {src.read_bytes()}
    for path in ("infrastructure/admin/tools/hooks/pre-commit", "infrastructure/deploy/tools/hooks/pre-commit"):
        for rev in git("log", "--format=%H", "-20", "--", path, check=False).stdout.split():
            blob = git("show", "%s:%s" % (rev, path), check=False)
            if blob.returncode == 0:
                ours.add(blob.stdout.encode("utf-8").replace(b"\r\n", b"\n"))
    if old.read_bytes().replace(b"\r\n", b"\n") in ours:
        old.unlink()


def sparse_checkout(pid: str, cfg: dict, git):
    """Рабочая копия проекта выгружает на диск только общий набор и свой журнал. Чужие журналы, пришедшие
    с main, остаются в git - слияние и коммит несут их как есть, - но на диске их нет: проект их не видит и не
    читает (правило владельца 28.09.2026; выгрузка частью - 30.09.2026). git sparse-checkout, режим cone:
    файлы корня выгружаются всегда, папки - названные. Настройка - этой рабочей копии (config.worktree):
    хранилище ПК и копии соседних проектов целы. Ключ sparseCheckout: false в local\\paths.json - целиком."""
    on = git("config", "--worktree", "--bool", "core.sparseCheckout", check=False).stdout.strip() == "true"
    if cfg.get("sparseCheckout", True) is False:
        if on:
            git("sparse-checkout", "disable", check=False)
            print("выгрузка целиком: sparseCheckout выключен в local\\paths.json")
        return
    want = git("ls-tree", "-d", "--name-only", "HEAD", "--", *COMMON, check=False).stdout.split() + ["projects/" + pid]
    if on and sorted(git("sparse-checkout", "list", check=False).stdout.split()) == sorted(want):
        return
    if git("config", "extensions.worktreeConfig", check=False).stdout.strip() != "true":
        git("config", "extensions.worktreeConfig", "true", check=False)
    r = git("sparse-checkout", "set", "--cone", "--", *want, check=False)
    if git("config", "--local", "--bool", "core.sparseCheckout", check=False).stdout.strip() == "true":
        # общий конфиг сделал бы частичными хранилище и все копии - назад
        git("sparse-checkout", "disable", check=False)
        git("config", "--local", "--unset", "core.sparseCheckout", check=False)
        print("выгрузка частью не включена: git пишет её в общий конфиг хранилища - нужен git новее")
    elif r.returncode != 0:
        print("выгрузка частью не включена: %s" % (r.stderr.strip().splitlines() or [""])[0])
    else:
        print("выгрузка частью: на диске %s и файлы корня; чужие журналы - только в git" % ", ".join(want))
