// Exécutée dans le monde isolé du cahier français, après autorisation de la commande.
export async function interfaceVisible(profil, commande, action) {
  const { avant, changements, reservation } = commande
  function verifierContexte() {
    if (action !== 'enregistrer' || !profil.ecritureValidee || Date.now() >= commande.expire * 1000 ||
        location.origin !== 'https://app.zenchef.com' || location.hash !== '#/tables/bookings/daily/' + avant.date ||
        parId('restaurant-selector-toggle-btn')?.innerText.trim() !== profil.nomRestaurant)
      throw Error('Service différent, commande expirée ou écriture désactivée.')
  }
  function visibles(racine, selecteur) {
    return [...racine.querySelectorAll(selecteur)].filter(e => e.checkVisibility() && e.getClientRects().length)
  }
  function parId(id, racine = document) {
    const liste = visibles(racine, '[data-testid="' + CSS.escape(id) + '"]')
    if (liste.length > 1) throw Error('Commande ambiguë dans Zenchef.')
    return liste[0]
  }
  async function attendre(lire) {
    for (let i = 0; i < 60; i++) {
      const valeur = lire()
      if (valeur) return valeur
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    throw Error('Vérifier le formulaire et les décisions en attente dans Zenchef.')
  }
  function cliquer(el) {
    verifierContexte()
    if (!el || el.disabled || el.getAttribute('aria-disabled') === 'true') throw Error('Option indisponible.')
    el.click()
  }
  const nettoyer = texte => String(texte).trim().replace(/\s+/gu, ' ').toLocaleLowerCase('fr')
  verifierContexte()
  if (!/^\d+$/.test(reservation) || parId('modify-booking-new-btn') || parId('reservation-form-save-btn'))
    throw Error('Fermer la fiche ouverte pour repartir du cahier.')
  const [ligne, ...autres] = visibles(document, 'tbody tr[id="' + CSS.escape(reservation) + '"]')
  const client = ligne && parId('booking-list-cell-customer', ligne)
  if (!client || autres.length || nettoyer(client.innerText) !== nettoyer(avant.nom))
    throw Error('La ligne de réservation a changé.')
  const titres = [...ligne.closest('table').querySelectorAll('thead th')].map(e => e.innerText.trim())
  if (ligne.cells[titres.indexOf('Heure')]?.innerText.trim() !== avant.heure ||
      Number(ligne.cells[titres.indexOf('Personnes')]?.innerText.trim()) !== avant.couverts)
    throw Error('Les valeurs du cahier ont changé.')
  cliquer(client)
  cliquer(await attendre(() => parId('modify-booking-new-btn')))
  const save = await attendre(() => parId('reservation-form-save-btn'))
  const form = save.closest('form')
  if (!form) throw Error('Formulaire Zenchef absent.')
  const champ = id => parId(id, form)
  const cible = { ...avant, ...changements }
  function personnes() {
    const bouton = champ('reservation-form-pax')?.querySelector('[role="radio"][aria-checked="true"]')
    return Number(champ('reservation-form-pax-custom-input-input')?.value ?? bouton?.innerText.trim())
  }
  function heure() {
    return champ('reservation-form-timeslot-active-btn')?.innerText.trim().match(/^\d{2}:\d{2}/)?.[0]
  }
  function verifierIdentite() {
    verifierContexte()
    const nom = champ('booking-identity-lastname-input')?.value
    const prenom = champ('booking-identity-firstname-input')?.value
    if (!form.isConnected || !nom || prenom === undefined || nettoyer(nom + ' ' + prenom) !== nettoyer(avant.nom))
      throw Error('Le nom affiché dans le formulaire diffère de la réservation.')
  }
  verifierIdentite()
  if (heure() !== avant.heure || personnes() !== avant.couverts) throw Error('Valeurs initiales différentes.')
  if (changements.couverts !== undefined) {
    const n = changements.couverts
    if (!Number.isInteger(n) || n < 1 || n > 500) throw Error('Nombre de couverts invalide.')
    if (n <= 8) cliquer(champ('reservation-form-pax-' + n))
    else {
      if (!champ('reservation-form-pax-custom-input-input')) cliquer(champ('reservation-form-pax-more'))
      const input = await attendre(() => champ('reservation-form-pax-custom-input-input'))
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, String(n))
      input.dispatchEvent(new Event('input', { bubbles: true }))
      input.dispatchEvent(new Event('change', { bubbles: true }))
      input.blur()
    }
    await attendre(() => personnes() === n)
  }
  if (changements.heure !== undefined) {
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(changements.heure)) throw Error('Heure invalide.')
    if (heure() !== changements.heure) {
      cliquer(champ('reservation-form-timeslot-active-btn'))
      cliquer(await attendre(() => champ('reservation-form-timeslot-' + changements.heure + '-btn')))
    }
  }
  await attendre(() => heure() === cible.heure && personnes() === cible.couverts)
  verifierIdentite()
  const labels = visibles(form, 'span').filter(e => e.textContent.trim() === 'Envoyer une notification de modification')
  const cases = labels.length === 1 ? labels[0].parentElement.querySelectorAll('input[type="checkbox"]') : []
  if (cases.length !== 1 || cases[0].checked || cases[0].indeterminate)
    throw Error('Décision requise pour la notification de modification.')
  cliquer(champ('reservation-form-save-btn'))
  await attendre(() => !parId('reservation-form-save-btn'))
  return { action: 'relire' }
}
