from fastapi.testclient import TestClient


def test_validation_bench_detects_all_seeded_bugs_with_zero_false_positives(
    client: TestClient,
) -> None:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "bench@qastudio.example",
            "full_name": "Bench Runner",
            "password": "StrongPassword!123",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    run_resp = client.post("/api/v1/validation-bench/run", headers=headers)
    assert run_resp.status_code == 201
    body = run_resp.json()
    assert body["seeded_bugs_total"] == 5
    assert body["detected_true_positives"] == 5
    assert body["missed_false_negatives"] == 0
    assert body["false_positives"] == 0
    assert body["metrics_json"]["precision"] == 1.0
    assert body["metrics_json"]["recall"] == 1.0

    history = client.get("/api/v1/validation-bench/runs", headers=headers)
    assert history.status_code == 200
    assert len(history.json()) == 1
    assert history.json()[0]["id"] == body["id"]
