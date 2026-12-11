import { interfaceVisible } from './interface.js'
import { lireCahier } from './cahier.js'
import { profil } from './profil.js'

const serveur = 'https://fichesapp-production.up.railway.app/api/zenchef/poste/'
const stockage = chrome.storage.local
void stockage.setAccessLevel({ accessLevel: 'TRUSTED_CONTEXTS' })

async function appel(secret, chemin, body = {}) {
  const r = await fetch(serveur + chemin, { method: 'POST', credentials: 'omit', redirect: 'error',
    headers: { 'Content-Type': 'application/json', 'X-Albert': '1', Authorization: 'Bearer ' + secret },
    body: JSON.stringify(body), signal: AbortSignal.timeout(10000) })
  if (!r.ok) throw Error((await r.json()).erreur?.message || 'Poste Albert indisponible.')
  return r.json()
}

async function cycle() {
  const { secret, origine, cours } = await stockage.get(['secret', 'origine', 'cours'])
  if (!secret || !origine || !profil) return
  const tabs = await chrome.tabs.query({ url: origine + '/*' })
  if (tabs.length !== 1) {
    await stockage.set({ message: 'Ouvrir un seul onglet Zenchef connecté au service.' })
    return
  }
  const tabId = tabs[0].id
  // Une interruption après l’autorisation d’écriture ne provoque qu’une relecture.
  let travail = cours
  if (!travail) {
    const { commande } = await appel(secret, 'prendre')
    if (!commande) return
    travail = { commande, phase: commande.etat === 'relecture' ? 'relecture' : 'lecture' }
    await stockage.set({ cours: travail })
  }
  const c = travail.commande
  const rapport = body => appel(secret, c.id, body)
  async function lire(action) {
    const [frame] = await chrome.scripting.executeScript({ target: { tabId }, func: action === 'enregistrer' ? interfaceVisible : lireCahier,
      args: [profil, c, action] })
    if (!frame?.result) throw Error('Lecture impossible. Vérifier la connexion et le service Zenchef.')
    return frame.result
  }
  async function finir(resultat) {
    await stockage.set({ message: resultat.detail || resultat.etat })
    await stockage.remove('cours')
  }
  if (travail.phase === 'rapport') {
    await finir(await rapport(travail.rapport))
    return
  }
  async function rendre(body) {
    await stockage.set({ cours: { commande: c, phase: 'rapport', rapport: body } })
    await finir(await rapport(body))
  }
  if (travail.phase === 'lecture') {
    let observation
    try { observation = await lire('avant') }
    catch (e) { await rendre({ action: 'bloquer', detail: e.message.slice(0, 240) }); return }
    if (observation.action === 'choix') { await rendre(observation); return }
    if (Object.entries(c.avant).some(([k, v]) => observation.valeurs[k] !== v)) {
      await rendre({ action: 'bloquer', detail: 'Zenchef affiche ' + observation.valeurs.heure + ' et ' +
        observation.valeurs.couverts + ' couverts. Vérifier le client, le service et les valeurs attendues.' })
      return
    }
    if (!Object.keys(c.changements).length) { await rendre(observation); return }
    if (!profil.ecritureValidee) { await rendre({ action: 'bloquer', detail: 'Seule la lecture est validée sur ce poste.' }); return }
    c.reservation = observation.reservation
    await stockage.set({ cours: { commande: c, phase: 'relecture' } })
    const autorisation = await rapport(observation)
    if (autorisation.etat !== 'sauvegarde') { await finir(autorisation); return }
    try { await lire('enregistrer') }
    catch (e) { await rendre({ action: 'bloquer', detail: 'Vérifier Zenchef : ' + e.message.slice(0, 200) }); return }
  }
  // Recharger le service avant de lire les valeurs enregistrées côté Zenchef.
  await chrome.tabs.reload(tabId)
  for (let i = 0; i < 30; i++) {
    await new Promise(resolve => setTimeout(resolve, 350))
    if ((await chrome.tabs.get(tabId)).status !== 'complete') continue
    let apres
    try { apres = await lire('apres') } catch { continue }
    const cible = { ...c.avant, ...c.changements }
    const correspond = attendu => Object.entries(attendu).every(([k, v]) => apres.valeurs?.[k] === v)
    if (apres.reservation === c.reservation && (correspond(cible) || (c.etat === 'relecture' && correspond(c.avant)))) {
      await rendre(apres)
      return
    }
  }
  await rendre({ action: 'bloquer', detail: 'Sauvegarde non confirmée. Contrôler la réservation dans Zenchef.' })
}

let actif = false
async function travailler() {
  if (actif) return
  actif = true
  try { await cycle() } catch (e) { await stockage.set({ message: e.message }) }
  finally { actif = false }
}
chrome.runtime.onInstalled.addListener(() => chrome.alarms.create('poste', { periodInMinutes: 1 }))
chrome.runtime.onStartup.addListener(() => chrome.alarms.create('poste', { periodInMinutes: 1 }))
chrome.alarms.onAlarm.addListener(alarme => { if (alarme.name === 'poste') void travailler() })
