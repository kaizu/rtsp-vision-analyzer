__all__ = ["Client", "Server", "main"]


def __getattr__(name: str):
    if name == "Client":
        from vision_analyzer.state_estimation_sila2.generated import Client

        return Client
    if name == "Server":
        from vision_analyzer.state_estimation_sila2.server import Server

        return Server
    if name == "main":
        from vision_analyzer.state_estimation_sila2.main import main

        return main
    raise AttributeError(name)
