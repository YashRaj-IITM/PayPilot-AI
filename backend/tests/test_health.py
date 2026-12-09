def test_health_endpoint(client):
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.get_json() == {
        "success": True,
        "application": "PayPilot AI",
        "status": "operational",
        "version": "1.0.0",
    }


def test_only_one_analyze_route(app):
    rules = [r for r in app.url_map.iter_rules() if r.rule.endswith("/analyze")]
    assert [r.endpoint for r in rules] == ["procurement.analyze_procurement_request"]
