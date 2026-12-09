"""Essai Chromium local : DOM entièrement fictif, aucune requête Zenchef."""
import os
import time
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = (ROOT / "extension-zenchef/interface.js").read_text().replace("export async", "async", 1)
CHAMPS = {key: "." + key for key in ("nom", "date", "heure", "couverts", "id")}
PROFIL = dict(restaurant="#restaurant", nomRestaurant="Test", jour="#jour", ligne=".ligne",
              liste=CHAMPS, editeur="dialog", formulaire=CHAMPS, decision=".decision",
              ouvrir=".ouvrir", enregistrer=".enregistrer", ecritureValidee=True)
AVANT = dict(nom="Test Dupont", date="2030-06-05", heure="12:00", couverts=12)
PAGE = """<p id="restaurant">Test</p><p id="jour">05/06/2030</p>
<div class="ligne"><span class="id">101</span><span class="nom">Test Dupont</span>
<span class="date">05/06/2030</span><span class="heure"></span><span class="couverts"></span>
<button class="ouvrir">Ouvrir</button></div><dialog><span class="id">101</span><span class="nom">Test Dupont</span>
<span class="date">05/06/2030</span><input type="time" class="heure"><input type="number" class="couverts">
<button class="enregistrer">Enregistrer</button></dialog>
<script>
const modal = document.querySelector('dialog'), row = document.querySelector('.ligne');
for(const [k,v] of Object.entries({heure:'12:00',couverts:'12'})) row.querySelector('.'+k).textContent = localStorage[k] || v;
row.querySelector('button').onclick = () => {
  for(const k of ['heure','couverts']) modal.querySelector('.'+k).value=row.querySelector('.'+k).textContent;
  modal.showModal();
};
modal.querySelector('button').onclick = () => {
  for(const k of ['heure','couverts']) localStorage[k]=modal.querySelector('.'+k).value;
  modal.close();
};
</script>"""


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"), args=["--no-sandbox"])
        page = browser.new_page()
        page.route("https://fictif.test/**", lambda route: route.fulfill(content_type="text/html", body=PAGE))
        page.goto("https://fictif.test/")
        def executer(action, commande):
            return page.evaluate("async ([profil, c, action]) => (" + INTERFACE + ")(profil, c, action)",
                                 [PROFIL, commande, action])
        for changements in [{"heure": "12:45"}, {"couverts": 14}, {"heure": "12:30", "couverts": 18}]:
            page.evaluate("localStorage.clear()")
            page.reload()
            c = dict(avant=AVANT, changements=changements, expire=int(time.time()) + 600)
            observation = executer("avant", c)
            assert observation["valeurs"] == AVANT
            c["reservation"] = observation["reservation"]
            assert executer("enregistrer", c)["action"] == "relire"
            page.reload()
            assert executer("apres", c)["valeurs"] == {**AVANT, **changements}
        page.evaluate("localStorage.clear()")
        page.reload()
        page.evaluate("""() => {let clone=document.querySelector('.ligne').cloneNode(true);
            clone.querySelector('.id').textContent='102'; document.body.append(clone)}""")
        del c["reservation"]
        assert executer("avant", c)["choix"] == ["101", "102"]
        c["reservation"] = "101"
        page.locator(".ligne .couverts").first.evaluate("(el) => el.textContent='16'")
        try:
            executer("enregistrer", c)
        except Error as e:
            assert "changé" in str(e)
        else:
            raise AssertionError("Une valeur concurrente aurait dû bloquer la sauvegarde")
        assert page.evaluate("localStorage.length") == 0
        browser.close()
        print("Chromium : heure, couverts, modification combinée, doublon, conflit et relecture OK.")


if __name__ == "__main__":
    main()
