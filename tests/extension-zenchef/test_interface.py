"""Formulaire français simulé, aucun appel réseau à Zenchef."""
import os
import time
from pathlib import Path

from playwright.sync_api import Error, sync_playwright
from test_cahier import PAGE, LECTEUR

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = (ROOT / "extension-zenchef/interface.js").read_text().replace("export async", "async", 1)
PROFIL = dict(nomRestaurant="albert brussels", ecritureValidee=True)
AVANT = dict(nom="Client fictif", date="2026-12-11", heure="12:30", couverts=2)
FORMULAIRE = """
<button hidden data-testid="modify-booking-new-btn">Modifier la réservation</button>
<form hidden>
<input data-testid="booking-identity-lastname-input" value="Client">
<input data-testid="booking-identity-firstname-input" value="fictif">
<div data-testid="reservation-form-pax">
<button type="button" role="radio" data-testid="reservation-form-pax-2" aria-checked="true">2</button>
<button type="button" role="radio" data-testid="reservation-form-pax-3">3</button>
<button type="button" role="radio" data-testid="reservation-form-pax-more">Plus</button></div>
<input hidden type="number" data-testid="reservation-form-pax-custom-input-input">
<div role="button" data-testid="reservation-form-timeslot-active-btn">12:30</div>
<div hidden role="button" data-testid="reservation-form-timeslot-12:45-btn">12:45</div>
<div><span>Envoyer une notification de modification</span><input type="checkbox"></div>
<button type="button" data-testid="reservation-form-save-btn">Enregistrer</button>
</form>
<script>
const byId=id=>document.querySelector('[data-testid="'+id+'"]'), form=document.querySelector('form');
const cells=document.querySelector('tr[id]').cells;
cells[2].textContent=localStorage.couverts||'2'; cells[0].textContent=localStorage.heure||'12:30';
byId('booking-list-cell-customer').onclick=()=>byId('modify-booking-new-btn').hidden=false;
byId('modify-booking-new-btn').onclick=()=>form.hidden=false;
const custom=byId('reservation-form-pax-custom-input-input'), slot=byId('reservation-form-timeslot-active-btn');
for(const b of form.querySelectorAll('[role=radio]')) b.onclick=()=>{
  form.querySelector('[aria-checked=true]').setAttribute('aria-checked','false');
  b.setAttribute('aria-checked','true');custom.hidden=b.textContent!=='Plus';
};
slot.onclick=()=>byId('reservation-form-timeslot-12:45-btn').hidden=false;
byId('reservation-form-timeslot-12:45-btn').onclick=()=>slot.textContent='12:45';
byId('reservation-form-save-btn').onclick=()=>{
  localStorage.heure=slot.textContent;
  localStorage.couverts=custom.hidden ? form.querySelector('[aria-checked=true]').textContent : custom.value;
  form.hidden=true;
};
</script>"""


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"), args=["--no-sandbox"])
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=PAGE+FORMULAIRE))
        page.goto("https://app.zenchef.com/zw#/tables/bookings/daily/2026-12-11")
        commande = dict(avant=AVANT, reservation="101", expire=int(time.time()) + 600)

        def executer(source, action):
            return page.evaluate("([p,c,a]) => (" + source + ")(p,c,a)", [PROFIL, commande, action])

        for d in [{"couverts": 3}, {"heure": "12:45"}, {"heure": "12:45", "couverts": 15}]:
            page.evaluate("localStorage.clear()")
            page.reload()
            commande["changements"] = d
            assert executer(LECTEUR, "avant")["valeurs"] == AVANT
            assert executer(INTERFACE, "enregistrer")["action"] == "relire"
            page.reload()
            assert executer(LECTEUR, "apres")["valeurs"] == {**AVANT, **d}

        for script, motif in [
            ("document.querySelector('input[type=checkbox]').checked = true", "notification"),
            ("document.querySelector('tr[id]').cells[2].textContent = '16'", "valeurs"),
            ("document.querySelector('[data-testid=booking-identity-lastname-input]').value='Autre'", "nom"),
        ]:
            page.evaluate("localStorage.clear()")
            page.reload()
            page.evaluate(script)
            try:
                executer(INTERFACE, "enregistrer")
            except Error as e:
                assert motif in str(e), e
            else:
                raise AssertionError(motif)
            assert page.evaluate("localStorage.length") == 0
        browser.close()
        print("Éditeur : heure, couverts, grande table, relecture et trois protections vérifiés.")


if __name__ == "__main__":
    main()
