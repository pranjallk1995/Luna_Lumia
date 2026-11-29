import asyncio
import unittest

from app.integrations.devices import WizDiscovery, WizLightAdapter
from app.core.models import LightState
from app.services.application import LightControlService


class FakeRepository:
    def __init__(self): self.saved=[]
    def targets(self,target_type,target_id): return [{"id":1,"ip_address":"192.168.1.8","name":"Test"}]
    def update_state(self,light_id,**values): self.saved.append((light_id,values)); return {"id":light_id,**values}


class FakeAdapter:
    def __init__(self): self.calls=[]
    async def apply(self,ip_address,**state): self.calls.append((ip_address,state))
    async def status(self,ip_address):
        self.calls.append((ip_address,"status"))
        return {"mac_address":None,"on":True,"brightness":64,"color":"#AABBCC"}


class DeviceTests(unittest.TestCase):
    def test_hex_to_rgb(self): self.assertEqual(WizLightAdapter.rgb("#12A0FF"),(18,160,255))
    def test_controller_applies_and_persists_state(self):
        repo,adapter=FakeRepository(),FakeAdapter()
        result=asyncio.run(LightControlService(repo,adapter).control("light",1,LightState(on=True,brightness=42,color="#123456")))
        self.assertTrue(result[0]["ok"]); self.assertEqual(adapter.calls[0][0],"192.168.1.8"); self.assertEqual(repo.saved[0][1]["brightness"],42)
    def test_controller_polls_and_persists_status(self):
        repo,adapter=FakeRepository(),FakeAdapter()
        result=asyncio.run(LightControlService(repo,adapter).poll_statuses())
        self.assertTrue(result[0]["ok"])
        self.assertEqual(repo.saved[0][1],{"on":True,"brightness":64,"color":"#AABBCC","reachable":True})
    def test_bulb_color_includes_its_white_channel(self):
        self.assertEqual(WizLightAdapter.shown_color((255,14,0),117),"#FF7B75")
        self.assertIsNone(WizLightAdapter.shown_color((None,None,None),0))
    def test_poll_keeps_the_saved_color_when_the_bulb_shows_it(self):
        class Repo(FakeRepository):
            def targets(self,target_type,target_id):
                return [{"id":1,"ip_address":"192.168.1.8","name":"A","color":"#EE6860"}]
        class Adapter(FakeAdapter):
            async def status(self,ip_address):
                return {"mac_address":None,"on":True,"brightness":100,"color":WizLightAdapter.shown_color((255,14,0),117)}
        repo=Repo()
        asyncio.run(LightControlService(repo,Adapter()).poll_statuses())
        self.assertEqual(repo.saved[0][1]["color"],"#EE6860")
    def test_poll_saves_a_color_changed_outside_lumia(self):
        class Repo(FakeRepository):
            def targets(self,target_type,target_id):
                return [{"id":1,"ip_address":"192.168.1.8","name":"A","color":"#EE6860"}]
        class Adapter(FakeAdapter):
            async def status(self,ip_address):
                return {"mac_address":None,"on":True,"brightness":100,"color":"#00FF00"}
        repo=Repo()
        asyncio.run(LightControlService(repo,Adapter()).poll_statuses())
        self.assertEqual(repo.saved[0][1]["color"],"#00FF00")
    def test_poll_does_not_save_a_playing_schemes_frame(self):
        class Engine:
            def playing(self): return {1:5}
        repo,adapter=FakeRepository(),FakeAdapter()
        result=asyncio.run(LightControlService(repo,adapter,Engine()).poll_statuses())
        self.assertTrue(result[0]["ok"])
        self.assertEqual(repo.saved[0][1],{"reachable":True})
    def test_saving_a_color_clears_the_temperature(self):
        from app.data.repositories import LightRepository
        calls=[]
        repo=LightRepository.__new__(LightRepository)
        repo.fetch_one=lambda sql,values: calls.append(values)
        repo.update_state(1,color="#EE6860")
        repo.update_state(1,color_temp=3000)
        repo.update_state(1,brightness=50)
        self.assertEqual([values[6] for values in calls],[True,False,False])
    def test_painted_keys_stay_until_the_light_is_recolored(self):
        from app.data.repositories import LightRepository
        calls=[]
        repo=LightRepository.__new__(LightRepository)
        repo.fetch_one=lambda sql,values: calls.append(values)
        repo.update_state(1,color="#000000",keys={"A":"#FF0000"})
        repo.update_state(1,color="#EE6860")
        repo.update_state(1,brightness=50)
        self.assertEqual([(values[3],values[5]) for values in calls],[(True,True),(False,True),(False,False)])
        self.assertEqual(calls[0][4].obj,{"A":"#FF0000"})
    def test_discovery_shape(self):
        discovery=WizDiscovery()
        async def fake_probe(ip_address):
            if ip_address != "192.168.1.8": return None
            return {"ip_address":ip_address,"mac_address":"AA:BB:CC:DD:EE:FF","protocol":"wiz"}
        discovery._probe=fake_probe
        result=asyncio.run(discovery.scan("192.168.1.255"))
        self.assertEqual(result,[{"ip_address":"192.168.1.8","mac_address":"AA:BB:CC:DD:EE:FF","protocol":"wiz"}])
    def test_discovery_ignores_refused_addresses(self):
        discovery=WizDiscovery()
        async def refusing_probe(ip_address):
            if ip_address.endswith(".8"):
                return {"ip_address":ip_address,"mac_address":None,"protocol":"wiz"}
            raise ConnectionRefusedError(111,"Connection refused")
        discovery._probe=refusing_probe
        result=asyncio.run(discovery.scan("192.168.1.255"))
        self.assertEqual([item["ip_address"] for item in result],["192.168.1.8"])
    def test_reported_color_temp_is_clamped(self):
        self.assertEqual(WizLightAdapter.clamp_color_temp(10000),6500)
        self.assertEqual(WizLightAdapter.clamp_color_temp(2700),2700)
        self.assertIsNone(WizLightAdapter.clamp_color_temp(None))
    def test_controller_forwards_and_persists_color_temp(self):
        repo,adapter=FakeRepository(),FakeAdapter()
        asyncio.run(LightControlService(repo,adapter).control("light",1,LightState(color_temp=3000)))
        self.assertEqual(adapter.calls[0][1]["color_temp"],3000); self.assertEqual(repo.saved[0][1]["color_temp"],3000)
    def test_on_target_needs_no_id(self):
        repo,adapter=FakeRepository(),FakeAdapter()
        asyncio.run(LightControlService(repo,adapter).control("on",None,LightState(color_temp=3000)))
        self.assertIsNone(adapter.calls[0][1]["on"])
    def test_color_change_records_light_as_on_without_sending_off(self):
        repo,adapter=FakeRepository(),FakeAdapter()
        asyncio.run(LightControlService(repo,adapter).control("light",1,LightState(color="#FF0000")))
        self.assertIsNone(adapter.calls[0][1]["on"])
        self.assertTrue(repo.saved[0][1]["on"])
    def test_poll_flags_a_different_bulb_answering_at_a_lights_ip(self):
        class Repo(FakeRepository):
            def targets(self,target_type,target_id):
                return [{"id":13,"ip_address":"192.168.1.9","name":"Bedroom","mac_address":"98:77:D5:D6:9E:A2"}]
        class SwappedAdapter(FakeAdapter):
            async def status(self,ip_address):
                return {"mac_address":"9877d5d6d5fe","on":False,"brightness":10,"color":None}
        repo=Repo()
        result=asyncio.run(LightControlService(repo,SwappedAdapter()).poll_statuses())
        self.assertTrue(result[0]["moved"]); self.assertFalse(result[0]["ok"])
        self.assertEqual(repo.saved,[])  # the other bulb's state is not written onto this light
    def test_poll_accepts_matching_mac_in_any_format(self):
        class Repo(FakeRepository):
            def targets(self,target_type,target_id):
                return [{"id":1,"ip_address":"192.168.1.8","name":"A","mac_address":"98:77:D5:D6:D5:FE"}]
        class Adapter(FakeAdapter):
            async def status(self,ip_address):
                return {"mac_address":"9877d5d6d5fe","on":True,"brightness":50,"color":None}
        repo=Repo()
        self.assertTrue(asyncio.run(LightControlService(repo,Adapter()).poll_statuses())[0]["ok"])
        self.assertNotIn("mac_address",repo.saved[0][1])
    def test_adapter_turns_bulb_off_for_black_frames(self):
        import app.integrations.devices as devices
        calls=[]
        class Bulb:
            mac=None
            async def turn_off(self): calls.append("off")
            async def turn_on(self,pilot): calls.append(("on",pilot.pilot_params))
            async def async_close(self): pass
        original=devices.wizlight
        devices.wizlight=lambda ip: Bulb()
        try:
            asyncio.run(WizLightAdapter().apply("10.0.0.1",brightness=40,color="#000000"))
            asyncio.run(WizLightAdapter().apply("10.0.0.1",color="#FF0000"))
        finally:
            devices.wizlight=original
        self.assertEqual(calls[0],"off"); self.assertEqual(calls[1][0],"on")
    def test_controller_records_black_as_off(self):
        repo,adapter=FakeRepository(),FakeAdapter()
        asyncio.run(LightControlService(repo,adapter).control("light",1,LightState(color="#000000")))
        self.assertEqual(adapter.calls[0][1]["on"],False)
        self.assertFalse(repo.saved[0][1]["on"]); self.assertIsNone(repo.saved[0][1]["color"])


class SlowAdapter:
    """Bulb 2 never answers; the others answer at once."""

    def __init__(self, timeout): self.timeout=timeout
    async def apply(self,ip_address,**state):
        if ip_address.endswith(".2"):
            await asyncio.wait_for(asyncio.sleep(10), self.timeout)


class ManyLights(FakeRepository):
    def targets(self,target_type,target_id): return [{"id":n,"ip_address":f"192.168.1.{n}","name":f"L{n}"} for n in range(1,9)]


class ConcurrentControlTests(unittest.TestCase):
    def test_lights_are_switched_together_and_a_silent_bulb_is_reported(self):
        import time
        repo=ManyLights()
        started=time.monotonic()
        result=asyncio.run(LightControlService(repo,SlowAdapter(0.3)).control("all",None,LightState(on=False)))
        self.assertLess(time.monotonic()-started,0.6)  # one timeout, not one per bulb
        failed=[r for r in result if not r["ok"]]
        self.assertEqual([r["light"]["id"] for r in failed],[2])
        self.assertEqual(failed[0]["error"],"The bulb did not answer in time.")
        self.assertEqual(sum(r["ok"] for r in result),7)
