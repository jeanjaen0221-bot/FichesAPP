// Exécutée seule dans l’onglet, à partir des repères du cahier français de Zenchef.
export function lireCahier(profil, commande, action) {
  if (!['avant', 'apres'].includes(action)) throw Error('Seule la lecture du cahier est disponible.')
  const visible = el => el.checkVisibility() && el.getClientRects().length > 0
  function unique(selecteur) {
    const elements = [...document.querySelectorAll(selecteur)].filter(visible)
    if (elements.length !== 1) throw Error('Le cahier Zenchef attendu est indisponible.')
    return elements[0]
  }
  const route = /^#\/tables\/bookings\/daily\/(\d{4}-\d{2}-\d{2})$/.exec(location.hash)
  const date = commande.avant.date
  if (location.origin !== 'https://app.zenchef.com' || route?.[1] !== date)
    throw Error('Ouvrir le cahier à la date de la fiche.')
  const texte = el => el.innerText.trim()
  if (texte(unique('[data-testid="restaurant-selector-toggle-btn"]')) !== profil.nomRestaurant)
    throw Error('Le restaurant affiché ne correspond pas à Albert.')
  const jour = new Intl.DateTimeFormat('fr-BE', { weekday: 'short', day: 'numeric', month: 'short',
    timeZone: 'Europe/Brussels' }).format(new Date(date + 'T12:00:00Z'))
  const normaliser = valeur => valeur.toLowerCase().replace(/[.,]/g, '').replace(/\s+/g, ' ').trim()
  if (normaliser(texte(unique('[data-testid="reservation-topnavbar-calendar-open-btn"]'))) !== normaliser(jour))
    throw Error('Attendre que la date affichée corresponde au service.')
  const cellulesClient = [...document.querySelectorAll('[data-testid="booking-list-cell-customer"]')].filter(visible)
  const tables = new Set(cellulesClient.map(el => el.closest('table')))
  if (tables.size !== 1 || tables.has(null)) throw Error('Afficher la liste des réservations du service.')
  const [table] = tables
  const titres = [...table.querySelectorAll('thead th')].map(texte)
  function colonne(nom) {
    const index = titres.indexOf(nom)
    if (index < 0 || index !== titres.lastIndexOf(nom)) throw Error('Colonne indisponible : ' + nom)
    return index
  }
  const heure = colonne('Heure'), couverts = colonne('Personnes'), nom = colonne('Nom du client')
  const candidats = []
  for (const client of cellulesClient) {
    const ligne = client.closest('tr[id]')
    if (!ligne || !ligne.cells[nom]?.contains(client) || !/^\d+$/.test(ligne.id))
      throw Error('Structure de réservation inconnue.')
    const valeurs = { date, nom: texte(client), heure: texte(ligne.cells[heure]), couverts: Number(texte(ligne.cells[couverts])) }
    const correspond = commande.reservation ? commande.reservation === ligne.id :
      valeurs.nom === commande.avant.nom && valeurs.heure === commande.avant.heure
    if (correspond) {
      if (!Number.isInteger(valeurs.couverts) || valeurs.couverts < 1) throw Error('Nombre de couverts illisible.')
      candidats.push({ action, reservation: ligne.id, valeurs })
    }
  }
  if (!candidats.length) throw Error('Réservation absente de la liste affichée.')
  if (candidats.length === 1) return candidats[0]
  const ids = candidats.map(r => r.reservation)
  if (new Set(ids).size !== ids.length) throw Error('Identifiant de réservation ambigu.')
  return { action: 'choix', choix: ids }
}
