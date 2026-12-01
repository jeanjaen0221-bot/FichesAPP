import { useEffect, useState } from 'react'
import { api, ouvrirPdf } from '../api'
import { useSession } from '../contexte'
import type { Fiche } from '../types'
import { Champ } from './ui'

// Page Fiches → « Imprimer… » : un seul PDF avec les fiches d'une période et des filtres
// (ex. les fiches confirmées du mois). Sans les annulées, sauf si on les choisit.

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
function periode(cle: string): [string, string] {
  const d = new Date()
  if (cle === 'semaine') {
    const lundi = new Date(d); lundi.setDate(d.getDate() - ((d.getDay() + 6) % 7))
    const dimanche = new Date(lundi); dimanche.setDate(lundi.getDate() + 6)
    return [iso(lundi), iso(dimanche)]
  }
  if (cle === 'mois') return [iso(new Date(d.getFullYear(), d.getMonth(), 1)), iso(new Date(d.getFullYear(), d.getMonth() + 1, 0))]
  if (cle === 'mois_prochain') return [iso(new Date(d.getFullYear(), d.getMonth() + 1, 1)), iso(new Date(d.getFullYear(), d.getMonth() + 2, 0))]
  return [iso(d), iso(d)]
}
const RACCOURCIS = [
  { cle: 'jour', libelle: "Aujourd'hui" }, { cle: 'semaine', libelle: 'Cette semaine' },
  { cle: 'mois', libelle: 'Ce mois' }, { cle: 'mois_prochain', libelle: 'Mois prochain' },
]

export default function ImprimerFiches({ statutInitial, espaceInitial, q, fermer }: {
  statutInitial: string; espaceInitial: string; q: string; fermer: () => void
}) {
  const { references } = useSession()
  const [[du, au], setPeriode] = useState<[string, string]>(periode('mois'))
  const [statut, setStatut] = useState(statutInitial)
  const [espace, setEspace] = useState(espaceInitial)
  const [variante, setVariante] = useState('complete')
  const [nombre, setNombre] = useState<number | null>(null)
  const [erreur, setErreur] = useState('')

  const filtres = { du, au, statut, espace, q }
  // Nombre de fiches qui seront imprimées, pour savoir avant d'ouvrir le PDF.
  useEffect(() => {
    setNombre(null)
    if (!du || !au || au < du) return
    let actuel = true
    api.get<Fiche[]>('/api/fiches', { ...filtres, periode: 'toutes', limite: 500 })
      .then((l) => actuel && setNombre(l.length)).catch(() => actuel && setNombre(null))
    return () => { actuel = false }
  }, [du, au, statut, espace, q])

  const imprimer = async () => {
    setErreur('')
    const params = new URLSearchParams(Object.entries({ ...filtres, variante }).filter(([, v]) => v) as [string, string][])
    try { await ouvrirPdf(`/api/fiches/pdf?${params}`) } catch (e) { setErreur((e as Error).message) }
  }

  return (
    <section className="carte">
      <h2>Imprimer des fiches</h2>
      <div className="puces-filtres">
        <span className="muet">Période</span>
        {RACCOURCIS.map((r) => {
          const [d, a] = periode(r.cle)
          return <button key={r.cle} type="button" className={`puce${du === d && au === a ? ' active' : ''}`} onClick={() => setPeriode([d, a])}>{r.libelle}</button>
        })}
      </div>
      <div className="ligne-champs">
        <Champ libelle="Du"><input type="date" value={du} onChange={(e) => setPeriode([e.target.value, au])} /></Champ>
        <Champ libelle="Au"><input type="date" value={au} onChange={(e) => setPeriode([du, e.target.value])} /></Champ>
        <Champ libelle="Statut">
          <select value={statut} onChange={(e) => setStatut(e.target.value)}>
            <option value="">Tous (sauf annulées)</option>
            {references?.statuts_fiche.map((s) => <option key={s.cle} value={s.cle}>{s.libelle}</option>)}
          </select>
        </Champ>
        <Champ libelle="Espace">
          <select value={espace} onChange={(e) => setEspace(e.target.value)}>
            <option value="">Tous</option>
            {references?.espaces.map((e) => <option key={e} value={e}>{e}</option>)}
          </select>
        </Champ>
        <Champ libelle="Version">
          <select value={variante} onChange={(e) => setVariante(e.target.value)}>
            <option value="complete">Complète (salle + cuisine)</option>
            <option value="salle">Salle</option>
            <option value="cuisine">Cuisine</option>
          </select>
        </Champ>
      </div>
      {q && <p className="aide">Avec la recherche « {q} ».</p>}
      {au < du && <div className="bandeau erreur">La fin de la période est avant le début.</div>}
      {erreur && <div className="bandeau erreur">{erreur}</div>}
      <div className="ligne-champs">
        <button type="button" className="principal" disabled={!nombre} onClick={imprimer}>
          {nombre === null ? 'Imprimer' : nombre === 0 ? 'Aucune fiche pour ces filtres' : `Imprimer ${nombre} fiche${nombre > 1 ? 's' : ''} (PDF)`}
        </button>
        <button type="button" onClick={fermer}>Fermer</button>
      </div>
    </section>
  )
}
