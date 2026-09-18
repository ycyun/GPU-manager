import shutil

from .cmd_runner import run_cmd


class PackageManager:
    """Detect separate package query and repository-install backends."""

    INSTALLERS = ("aspm", "dnf", "yum", "apt-get")
    QUERY_TOOLS = ("aspkg", "rpm", "dpkg")

    @classmethod
    def detect(cls):
        install_name = next((name for name in cls.INSTALLERS if shutil.which(name)), None)
        query_name = next((name for name in cls.QUERY_TOOLS if shutil.which(name)), None)
        if not install_name and not query_name:
            return None
        return cls(install_name=install_name, query_name=query_name)

    def __init__(self, install_name: str = None, query_name: str = None):
        self.install_name = install_name
        self.query_name = query_name
        self.name = install_name or query_name
        self.executable = shutil.which(self.name) if self.name else None
        self.install_executable = shutil.which(install_name) if install_name else None
        self.query_executable = shutil.which(query_name) if query_name else None
        self.can_install = bool(self.install_executable)

    def describe(self) -> dict:
        return {
            "name": self.name,
            "executable": self.executable,
            "install_manager": self.install_name,
            "query_manager": self.query_name,
            "install_executable": self.install_executable,
            "query_executable": self.query_executable,
            "can_install": self.can_install,
        }

    def install(self, package_name: str):
        if not self.can_install:
            return {
                "status": "error",
                "manager": self.query_name or self.name,
                "message": "No repository installer is available (aspm, dnf, yum, or apt-get).",
            }

        command = [self.install_executable, "install", "-y", package_name]
        result = run_cmd(command)
        return {
            "status": "success" if result.returncode == 0 else "error",
            "manager": self.install_name,
            "command": command,
            "return_code": result.returncode,
            "message": (result.stdout or result.stderr or "").strip(),
        }
