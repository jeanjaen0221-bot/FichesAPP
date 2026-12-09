// Fonction injectée dans le monde isolé de l'onglet. Aucun accès réseau.
export async function interfaceVisible(profil, commande, action) {
  const visible = el => el.checkVisibility() && el.getClientRects().length > 0
  const tous = (racine, selecteur) => [...racine.querySelectorAll(selecteur)].filter(visible)
  function seul(racine, selecteur) {
    const elements = tous(racine, selecteur)
    if (elements.length !== 1) throw Error('Champ absent ou ambigu dans Zenchef.')
    return elements[0]
  }
  const lire = (el, sel) => {
    const champ = seul(el, sel)
    return (champ.value ?? champ.innerText).trim()
  }
  function jour(texte) {
    const fr = /^(\d\d)\/(\d\d)\/(\d{4})$/.exec(texte)
    return fr ? [fr[3], fr[2], fr[1]].join('-') : texte
  }
  function contexte() {
    if (lire(document, profil.restaurant) !== profil.nomRestaurant ||
        jour(lire(document, profil.jour)) !== commande.avant.date) {
      throw Error('Ouvrir le bon restaurant et la date du service demandé.')
    }
    if (tous(document, profil.decision).length) throw Error('Décision requise dans Zenchef.')
  }
  function donnees(el, champs) {
    const nombre = lire(el, champs.couverts)
    if (!/^\d+$/.test(nombre)) throw Error('Nombre de couverts illisible.')
    return { nom: lire(el, champs.nom), date: jour(lire(el, champs.date)),
      heure: lire(el, champs.heure), couverts: Number(nombre) }
  }
  function egales(a, b) { return Object.keys(b).every(k => a[k] === b[k]) }
  function choisir() {
    contexte()
    const lignes = tous(document, profil.ligne).map(el => ({
      el, id: lire(el, profil.liste.id), valeurs: donnees(el, profil.liste),
    }))
    const candidats = lignes.filter(r => commande.reservation ? r.id === commande.reservation :
      r.valeurs.nom === commande.avant.nom && r.valeurs.date === commande.avant.date &&
      r.valeurs.heure === commande.avant.heure)
    if (!candidats.length) throw Error('Réservation absente du service affiché.')
    if (candidats.some(r => !r.id) || new Set(candidats.map(r => r.id)).size !== candidats.length)
      throw Error('Identifiant visible absent ou non unique.')
    return candidats
  }
  if (action !== 'enregistrer') {
    const candidats = choisir()
    if (candidats.length > 1) return { action: 'choix', choix: candidats.map(r => r.id) }
    const { id, valeurs } = candidats[0]
    return { action, reservation: id, valeurs }
  }
  if (!profil.ecritureValidee || Date.now() >= commande.expire * 1000) throw Error('Écriture désactivée ou expirée.')
  const [r] = choisir()
  if (!commande.reservation || !egales(r.valeurs, commande.avant)) throw Error('La réservation a changé.')
  const attendre = async (fn) => {
    for (let i = 0; i < 40; i++) {
      const v = fn()
      if (v) return v
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    throw Error('Éditeur Zenchef indisponible.')
  }
  seul(r.el, profil.ouvrir).click()
  const modal = await attendre(() => tous(document, profil.editeur)[0])
  function verifierEditeur() {
    contexte()
    if (seul(document, profil.editeur) !== modal || lire(modal, profil.formulaire.id) !== r.id)
      throw Error('L’éditeur ne correspond plus à la réservation.')
  }
  verifierEditeur()
  if (!egales(donnees(modal, profil.formulaire), commande.avant)) throw Error('Valeurs initiales différentes.')
  for (const [cle, valeur] of Object.entries(commande.changements)) {
    if (!['heure', 'couverts'].includes(cle)) throw Error('Champ inconnu.')
    const champ = seul(modal, profil.formulaire[cle])
    if (!(champ instanceof HTMLInputElement) || champ.disabled || champ.readOnly) throw Error('Champ indisponible.')
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(champ, String(valeur))
    champ.dispatchEvent(new Event('input', { bubbles: true }))
    champ.dispatchEvent(new Event('change', { bubbles: true }))
    await new Promise(resolve => setTimeout(resolve, 0))
    verifierEditeur()
  }
  if (!egales(donnees(modal, profil.formulaire), { ...commande.avant, ...commande.changements }))
    throw Error('Valeurs saisies non confirmées.')
  if (Date.now() >= commande.expire * 1000) throw Error('Demande expirée.')
  const bouton = seul(modal, profil.enregistrer)
  if (bouton.disabled) throw Error('Sauvegarde indisponible.')
  bouton.click()
  await attendre(() => { contexte(); return !modal.isConnected || !visible(modal) })
  return { action: 'relire' }
}
