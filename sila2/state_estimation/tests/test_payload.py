from vision_analyzer.state_estimation_sila2.payload import (
    build_analysis_payload,
    dump_analysis_payload,
)


def test_build_analysis_payload_uses_empty_result_shape():
    payload = build_analysis_payload(
        camera_id="camera_203",
        camera_name="Camera 203",
        camera_description="Monitors the incubator shelf.",
        result=None,
        states={"exists": {"description": "Plate is detected"}},
    )

    assert payload == {
        "camera_id": "camera_203",
        "camera_name": "Camera 203",
        "camera_description": "Monitors the incubator shelf.",
        "ts": None,
        "estimates": [],
    }


def test_dump_analysis_payload_is_stable_json():
    dumped = dump_analysis_payload(
        camera_id="camera_203",
        camera_name="Camera 203",
        camera_description="Monitors the incubator shelf.",
        result={
            "ts": 1.25,
            "rois": {
                "roi_1": {
                    "p_none": 0.1,
                    "probs": {"exists": 0.9},
                    "scores": {"exists": 0.95},
                }
            },
        },
        states={"exists": {"description": "Plate is detected"}},
    )

    assert dumped == (
        '{"camera_description":"Monitors the incubator shelf.","camera_id":"camera_203","camera_name":"Camera 203","estimates":['
        '{"description":"Plate is detected","prob":0.9,"roi":"roi_1","score":0.95,"state_name":"exists"},'
        '{"description":"None of the known states matches the observed target in this ROI.","prob":0.1,"roi":"roi_1","score":null,"state_name":"__none__"}'
        '],"ts":1.25}'
    )
