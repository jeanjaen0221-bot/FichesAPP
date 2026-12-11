"""Lecture de la structure du cahier observée sur Chrome, avec des clients fictifs."""
import os
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

LECTEUR = (Path(__file__).resolve().parents[2] / "extension-zenchef/cahier.js").read_text().replace("export function ", "function ", 1)
PAGE = """
<button data-testid="restaurant-selector-toggle-btn">albert brussels</button>
<button data-testid="reservation-topnavbar-calendar-open-btn">ven. 11 déc.</button>
<table><thead><tr><th>Heure</th><th>Nom du client</th><th>Personnes</th></tr></thead>
<tbody><tr data-group-row><td colspan="3">Groupe</td></tr>
<tr id="101"><td>12:30</td><td><div data-testid="booking-list-cell-customer">Client fictif</div></td><td>12</td></tr>
</tbody></table>
"""


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"), args=["--no-sandbox"])
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=PAGE))
        page.goto("https://app.zenchef.com/zw#/tables/bookings/daily/2026-12-11")
        valeurs = dict(nom="Client fictif", heure="12:30", date="2026-12-11", couverts=12)
        def lire(action="avant", **options):
            return page.evaluate("([p,c,a]) => (" + LECTEUR + ")(p,c,a)",
                                 [{"nomRestaurant": "albert brussels"}, {"avant": valeurs, **options}, action])
        assert lire() == dict(action="avant", reservation="101", valeurs=valeurs)
        page.evaluate("""() => {const r=document.getElementById('101'); const b=r.cloneNode(true);
                                b.id='102'; r.after(b)}""")
        assert lire() == dict(action="choix", choix=["101", "102"])
        assert lire(reservation="102")["reservation"] == "102"
        for action in ["enregistrer", "jour différent"]:
            try:
                if action == "enregistrer":
                    lire(action)
                else:
                    page.locator("button").nth(1).evaluate("el => el.textContent='sam. 12 déc.'")
                    lire()
            except Error:
                continue
            raise AssertionError(action)
        browser.close()
        print("Lecture, identifiants, homonymes, date et refus d’écriture vérifiés.")


if __name__ == "__main__":
    main()
