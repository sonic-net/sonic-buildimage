import pytest


class TestBufferProfile:
    @pytest.mark.parametrize("action", ["drop", "trim"])
    def test_valid_data_lossy(self, yang_model, action):
        data = {
            "sonic-buffer-pool:sonic-buffer-pool": {
                "sonic-buffer-pool:BUFFER_POOL": {
                    "BUFFER_POOL_LIST": [
                        {
                            "name": "egress_lossy_pool",
                            "type": "egress",
                            "mode": "dynamic"
                        }
                    ]
                }
            },
            "sonic-buffer-profile:sonic-buffer-profile": {
                "sonic-buffer-profile:BUFFER_PROFILE": {
                    "BUFFER_PROFILE_LIST": [
                        {
                            "name": "q_lossy_trim_profile",
                            "pool": "egress_lossy_pool",
                            "dynamic_th": "0",
                            "size": "0",
                            "packet_discard_action": action
                        }
                    ]
                }
            }
        }

        yang_model.load_data(data)

    @pytest.mark.parametrize(
        "action,error_message", [
            pytest.param('INVALID_VALUE', 'Invalid enumeration value', id="invalid-value")
        ]
    )
    def test_neg_packet_discard_action(self, yang_model, action, error_message):
        data = {
            "sonic-buffer-pool:sonic-buffer-pool": {
                "sonic-buffer-pool:BUFFER_POOL": {
                    "BUFFER_POOL_LIST": [
                        {
                            "name": "egress_lossy_pool",
                            "type": "egress",
                            "mode": "dynamic"
                        }
                    ]
                }
            },
            "sonic-buffer-profile:sonic-buffer-profile": {
                "sonic-buffer-profile:BUFFER_PROFILE": {
                    "BUFFER_PROFILE_LIST": [
                        {
                            "name": "q_lossy_trim_profile",
                            "pool": "egress_lossy_pool",
                            "dynamic_th": "0",
                            "size": "0",
                            "packet_discard_action": action
                        }
                    ]
                }
            }
        }

        yang_model.load_data(data, error_message)


BINDINGS = {
    "pg": {
        "sonic-buffer-pg:sonic-buffer-pg": {
            "sonic-buffer-pg:BUFFER_PG": {
                "BUFFER_PG_LIST": [
                    {"port": "Ethernet0", "pg_num": "0", "profile": "test_profile"}
                ]
            }
        }
    },
    "ingress-list": {
        "sonic-buffer-port-ingress-profile-list:sonic-buffer-port-ingress-profile-list": {
            "sonic-buffer-port-ingress-profile-list:BUFFER_PORT_INGRESS_PROFILE_LIST": {
                "BUFFER_PORT_INGRESS_PROFILE_LIST_LIST": [
                    {"port": "Ethernet0", "profile_list": ["base_profile", "test_profile"]}
                ]
            }
        }
    },
    "egress-list": {
        "sonic-buffer-port-egress-profile-list:sonic-buffer-port-egress-profile-list": {
            "sonic-buffer-port-egress-profile-list:BUFFER_PORT_EGRESS_PROFILE_LIST": {
                "BUFFER_PORT_EGRESS_PROFILE_LIST_LIST": [
                    {"port": "Ethernet0", "profile_list": ["base_profile", "test_profile"]}
                ]
            }
        }
    },
    "queue": {
        "sonic-buffer-queue:sonic-buffer-queue": {
            "sonic-buffer-queue:BUFFER_QUEUE": {
                "BUFFER_QUEUE_LIST": [
                    {"port": "Ethernet0", "qindex": "0", "profile": "test_profile"}
                ]
            }
        }
    }
}


def build_data(binding, action):
    test_profile = {
        "name": "test_profile",
        "pool": "test_pool",
        "dynamic_th": "0",
        "size": "0"
    }
    if action is not None:
        test_profile["packet_discard_action"] = action

    data = {
        "sonic-port:sonic-port": {
            "sonic-port:PORT": {
                "PORT_LIST": [
                    {
                        "name": "Ethernet0",
                        "lanes": "0,1,2,3",
                        "speed": "100000"
                    }
                ]
            }
        },
        "sonic-buffer-pool:sonic-buffer-pool": {
            "sonic-buffer-pool:BUFFER_POOL": {
                "BUFFER_POOL_LIST": [
                    {
                        "name": "test_pool",
                        "type": "egress",
                        "mode": "dynamic"
                    }
                ]
            }
        },
        "sonic-buffer-profile:sonic-buffer-profile": {
            "sonic-buffer-profile:BUFFER_PROFILE": {
                "BUFFER_PROFILE_LIST": [
                    {
                        "name": "base_profile",
                        "pool": "test_pool",
                        "dynamic_th": "0",
                        "size": "0"
                    },
                    test_profile
                ]
            }
        }
    }
    data.update(BINDINGS[binding])

    return data


class TestBufferProfileTrimmingEligible:
    @pytest.mark.parametrize("binding", ["pg", "ingress-list", "egress-list", "queue"])
    @pytest.mark.parametrize(
        "action", [
            pytest.param(None, id="no-action"),
            pytest.param("drop", id="drop")
        ]
    )
    def test_valid_data_not_eligible(self, yang_model, binding, action):
        yang_model.load_data(build_data(binding, action))

    def test_valid_data_eligible_queue(self, yang_model):
        yang_model.load_data(build_data("queue", "trim"))

    @pytest.mark.parametrize(
        "binding,error_message", [
            pytest.param("pg", "cannot be used by a priority group", id="pg"),
            pytest.param("ingress-list", "cannot be used in an ingress buffer profile", id="ingress-list"),
            pytest.param("egress-list", "cannot be used in an egress buffer profile", id="egress-list")
        ]
    )
    def test_neg_eligible(self, yang_model, binding, error_message):
        yang_model.load_data(build_data(binding, "trim"), error_message)
