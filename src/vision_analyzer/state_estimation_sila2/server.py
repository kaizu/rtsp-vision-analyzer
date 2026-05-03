from __future__ import annotations

from typing import Optional
from uuid import UUID, uuid4

from sila2.server import SilaServer

from vision_analyzer.state_estimation_sila2.config import StateEstimationSilaServerConfig
from vision_analyzer.state_estimation_sila2.feature_implementations import (
    StateEstimationProviderImpl,
)
from vision_analyzer.state_estimation_sila2.generated.stateestimationprovider import (
    StateEstimationProviderFeature,
)


class Server(SilaServer):
    def __init__(
        self,
        config: StateEstimationSilaServerConfig,
        *,
        server_uuid: Optional[UUID] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> None:
        camera_label = config.camera_data_path.name
        if name is None:
            name = config.server_name or f"StateEstimation-{camera_label}"
        if description is None:
            description = config.server_description or (
                f"State estimation SiLA2 server for {camera_label}"
            )
        super().__init__(
            server_name=name,
            server_description=description,
            server_type="VisionAnalyzerStateEstimation",
            server_version="0.1",
            server_vendor_url=config.server_vendor_url,
            server_uuid=server_uuid if server_uuid is not None else config.server_uuid or uuid4(),
        )

        self.stateestimationprovider = StateEstimationProviderImpl(
            self,
            camera_data_path=config.camera_data_path,
        )
        self.set_feature_implementation(
            StateEstimationProviderFeature,
            self.stateestimationprovider,
        )
