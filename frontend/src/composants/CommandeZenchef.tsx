import { useEffect, useState } from 'react'
import { api, messageErreur } from '../api'
import type { Fiche } from '../types'

type Commande = {
  id: string; etat: string; detail: string; choix: string[]
  avant: { nom: string; date: string; heure: string; couverts: number }
}
const libelles: Record<string, string> = {
  relire: 'En attente de relecture', relecture: 'Relecture seule', sans_changement: 'Aucun changement enregistré',
  attente: 'En attente du poste', lecture: 'Recherche dans Zenchef', choix: 'Choisir la réservation Zenchef',
  sauvegarde: 'Sauvegarde en cours', a_verifier: 'Résultat Zenchef à vérifier',
  partiel: 'Zenchef mis à jour — fiche Albert à vérifier', expiree: 'Demande expirée',
  terminee: 'Albert et Zenchef à jour', verifiee: 'Correspondance vérifiée', bloquee: 'Demande bloquée',
}

export default function CommandeZenchef({ fiche, modifie }: { fiche: Fiche; modifie: boolean }) {
  const [disponible, activer] = useState(false)
  const [visible, ouvrir] = useState(false)
  const [heure, setHeure] = useState(fiche.heure)
  const [couverts, setCouverts] = useState(String(fiche.couverts))
  const [commande, setCommande] = useState<Commande | null>(null)
  const [erreur, setErreur] = useState('')
  const [occupe, setOccupe] = useState(false)
  const chemin = '/api/zenchef/fiches/' + fiche.id
  useEffect(() => {
    let vivant = true
    async function lire() {
      try {
        const r = await api.get<{ disponible: boolean; commande: Commande | null }>(chemin)
        if (vivant) { activer(r.disponible); setCommande(r.commande) }
      } catch (e) { if (vivant && visible) setErreur(messageErreur(e)) }
    }
    void lire()
    const timer = visible ? window.setInterval(lire, 5000) : undefined
    return () => { vivant = false; clearInterval(timer) }
  }, [chemin, visible])
  async function agir(url: string, corps: object) {
    setOccupe(true); setErreur('')
    try { setCommande(await api.post<Commande>(url, corps)) }
    catch (e) { setErreur(messageErreur(e)) }
    finally { setOccupe(false) }
  }
  if (!disponible) return null
  const reprendre = '/api/zenchef/commandes/' + commande?.id + '/reprendre'
  return <section>
    <button type="button" onClick={() => ouvrir(!visible)}>Modifier dans Albert et Zenchef</button>
    {visible && <fieldset disabled={occupe || modifie}>
      <legend>{fiche.client.nom} · {fiche.date} · {fiche.heure} · {fiche.couverts} couverts</legend>
      <button type="button" onClick={() => agir(chemin, { version: fiche.version, verifier: true })}>Vérifier la correspondance</button>
      <label>Nouvelle heure <input type="time" value={heure} onChange={e => setHeure(e.target.value)} /></label>
      <label>Nouveau nombre de couverts <input type="number" min="1" max="500" value={couverts} onChange={e => setCouverts(e.target.value)} /></label>
      <button type="button" disabled={fiche.figee || !heure || !couverts} onClick={() => agir(chemin, { version: fiche.version, heure, couverts: Number(couverts) })}>Appliquer aux deux</button>
      {commande && <p role="status">{libelles[commande.etat]} · {commande.detail}
        {commande.etat === 'verifiee' && ` ${commande.avant.nom} · ${commande.avant.date} · ${commande.avant.heure} · ${commande.avant.couverts} couverts`}
        {commande.choix.map(id => <button key={id} type="button" onClick={() => agir(reprendre, { version: fiche.version, reservation: id })}>Réservation {id}</button>)}
        {commande.etat === 'a_verifier' && <button type="button" onClick={() => agir(reprendre, { version: fiche.version })}>Relire Zenchef après expiration</button>}
        {commande.etat === 'partiel' && <button type="button" onClick={() => agir(reprendre, { version: fiche.version })}>Reprendre uniquement Albert</button>}
        {commande.etat === 'terminee' && <button type="button" onClick={() => window.location.reload()}>Relire la fiche</button>}
      </p>}
      {erreur && <p role="alert">{erreur}</p>}
    </fieldset>}
    {visible && modifie && <p>Enregistre ou abandonne les changements locaux avant cette opération.</p>}
  </section>
}
