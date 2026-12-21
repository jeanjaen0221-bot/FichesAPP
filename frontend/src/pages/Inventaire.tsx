import { Fragment, useMemo, useRef, useState } from 'react'
import { api, Echec, formatInstant, ouvrirPdf } from '../api'
import { Erreur, Pastille, useAction, useCharger } from '../composants/ui'

type Emplacement = { code: string; nom: string }
type LigneStock = {
  id: string; nom: string; categorie: string | null; marque: string | null; format: string | null
  unite_stock: string; unite_stock_libelle: string; stock_min: number; stock_max: number; version: number
  quantites: Record<string, number | null>; total: number; stock_connu: boolean; sous_le_minimum: boolean
  au_dessus_du_maximum: boolean; dernier_inventaire_le: string | null; modifie_le: string | null
}
type Stock = {
  emplacements: Emplacement[]; categories: string[]; boissons: LigneStock[]; nombre: number
  sous_le_minimum: number; derniere_mise_a_jour: string | null
}
type Mouvement = {
  id: string; boisson: string | null; emplacement_nom: string; avant: number | null; apres: number; ecart: number | null
  genre: string; motif: string | null; utilisateur: string; canal: string; le: string | null
}
type InventaireResume = { id: string; source: string | null; date_comptage: string | null; nb_lignes: number; utilisateur: string; canal: string; cree_le: string | null; resume: { modifiees?: number; boissons?: number } }

const nb = (x: number | null | undefined) => (x === null || x === undefined ? '' : String(x).replace('.', ','))

export default function Inventaire() {
  const { donnees, erreur, recharger, setDonnees } = useCharger(() => api.get<Stock>('/api/achats/stock'))
  const [q, setQ] = useState('')
  const [categorie, setCategorie] = useState('')
  const [lieu, setLieu] = useState('')
  const [alerte, setAlerte] = useState(false)
  const [vue, setVue] = useState<'stock' | 'import' | 'historique'>('stock')
  const [ouverte, setOuverte] = useState<string | null>(null)
  const action = useAction()

  const lieux = useMemo(() => (donnees?.emplacements ?? []).filter((e) => !lieu || e.code === lieu), [donnees, lieu])
  const visibles = useMemo(() => {
    const mots = q.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').split(/\s+/).filter(Boolean)
    return (donnees?.boissons ?? []).filter((b) => {
      if (categorie && b.categorie !== categorie) return false
      if (lieu && b.quantites[lieu] === null) return false
      if (alerte && !b.sous_le_minimum) return false
      const texte = `${b.nom} ${b.categorie ?? ''} ${b.marque ?? ''} ${b.format ?? ''}`.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
      return mots.every((m) => texte.includes(m))
    })
  }, [donnees, q, categorie, lieu, alerte])
  const filtres = { categorie, emplacement: lieu, q, sous_le_minimum: alerte || undefined }
  const params = new URLSearchParams(Object.entries(filtres).filter(([, v]) => v).map(([k, v]) => [k, String(v)])).toString()

  const enregistrer = async (b: LigneStock, code: string, valeur: string) => {
    if (valeur.trim() === '' || Number(valeur.replace(',', '.')) === b.quantites[code]) return
    const r = await action.lancer(() => api.patch<{ stock: LigneStock }>(`/api/achats/stock/${b.id}`, {
      emplacement: code, quantite: valeur, version: b.version,
    }))
    if (r && donnees) setDonnees({ ...donnees, boissons: donnees.boissons.map((x) => (x.id === b.id ? { ...x, ...r.stock } : x)) })
    else recharger()
  }

  return (
    <>
      <section className="carte">
        <div className="filtres">
          <input placeholder="Rechercher une boisson…" value={q} onChange={(e) => setQ(e.target.value)} />
          <select value={categorie} onChange={(e) => setCategorie(e.target.value)}>
            <option value="">Toutes les catégories</option>
            {donnees?.categories.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select value={lieu} onChange={(e) => setLieu(e.target.value)}>
            <option value="">Tous les emplacements</option>
            {donnees?.emplacements.map((e) => <option key={e.code} value={e.code}>{e.nom}</option>)}
          </select>
          <label className="case"><input type="checkbox" checked={alerte} onChange={(e) => setAlerte(e.target.checked)} /> Sous le minimum</label>
        </div>
        <div className="ligne-champs">
          <div className="segments">
            {([['stock', 'Stock'], ['import', 'Importer un inventaire'], ['historique', 'Historique']] as const).map(([cle, l]) => (
              <button key={cle} className={vue === cle ? 'choisi' : ''} onClick={() => setVue(cle)}>{l}</button>
            ))}
          </div>
          <a className="bouton" href={`/api/achats/stock/export.csv${params ? `?${params}` : ''}`}>Export CSV</a>
          <button onClick={() => ouvrirPdf(`/api/achats/stock/export.pdf${params ? `?${params}` : ''}`)}>Export PDF</button>
          <span className="muet">
            {donnees ? `${visibles.length} référence(s)` : ''}
            {donnees?.derniere_mise_a_jour ? ` · mis à jour ${formatInstant(donnees.derniere_mise_a_jour)}` : ''}
          </span>
        </div>
        {!!donnees?.sous_le_minimum && (
          <div className="bandeau attention">
            <strong>{donnees.sous_le_minimum} boisson(s) sous le stock minimum.</strong>
            {!alerte && <button className="lien" onClick={() => setAlerte(true)}>Les afficher</button>}
            <span>Le réassort les reprend ; aucune commande n'est passée automatiquement.</span>
          </div>
        )}
        <Erreur message={erreur || action.erreur} />
      </section>

      {vue === 'import' && <ImportInventaire emplacements={donnees?.emplacements ?? []} surFin={() => { recharger(); }} />}
      {vue === 'historique' && <Historique />}

      {vue === 'stock' && (
        <section className="carte defilement">
          <table className="tableau tableau-stock">
            <thead>
              <tr>
                <th>Boisson</th><th>Unité</th>
                {lieux.map((e) => <th key={e.code} className="droite">{e.nom}</th>)}
                <th className="droite">Total</th><th className="droite">Min / max</th><th>Inventaire</th>
              </tr>
            </thead>
            <tbody>
              {visibles.map((b) => (
                <Fragment key={b.id}>
                  <tr className={b.sous_le_minimum ? 'ligne-alerte' : ''}>
                    <td>
                      <button className="lien" onClick={() => setOuverte(ouverte === b.id ? null : b.id)}>{b.nom}</button>
                      <div className="muet petit">{[b.categorie, b.marque, b.format].filter(Boolean).join(' · ')}</div>
                    </td>
                    <td>{b.unite_stock_libelle}</td>
                    {lieux.map((e) => (
                      <td key={e.code} className="droite">
                        <input key={`${b.version}-${b.quantites[e.code]}`} className="quantite" inputMode="decimal"
                          defaultValue={nb(b.quantites[e.code])} placeholder="—" aria-label={`${b.nom} – ${e.nom}`}
                          onBlur={(ev) => enregistrer(b, e.code, ev.target.value)}
                          onKeyDown={(ev) => { if (ev.key === 'Enter') (ev.target as HTMLInputElement).blur() }} />
                      </td>
                    ))}
                    <td className="droite"><strong>{b.stock_connu ? nb(b.total) : <span className="muet">—</span>}</strong>
                      {b.sous_le_minimum && <> <Pastille couleur="ambre">bas</Pastille></>}</td>
                    <td className="droite muet">{b.stock_min} / {b.stock_max}</td>
                    <td className="muet">{b.dernier_inventaire_le ? formatInstant(b.dernier_inventaire_le) : '—'}</td>
                  </tr>
                  {ouverte === b.id && <tr><td colSpan={lieux.length + 5}><Mouvements boissonId={b.id} /></td></tr>}
                </Fragment>
              ))}
            </tbody>
          </table>
          {donnees && visibles.length === 0 && <p className="muet">Aucune boisson pour ce filtre.</p>}
          <p className="aide">Saisir la quantité comptée dans une case puis Entrée : elle remplace l'ancienne (« — » = jamais compté à cet endroit).
            Min / max sont les seuils de réassort, pas le stock. Cliquer le nom d'une boisson pour son historique.</p>
        </section>
      )}
    </>
  )
}

function Mouvements({ boissonId }: { boissonId: string }) {
  const { donnees, erreur } = useCharger(() => api.get<{ mouvements: Mouvement[] }>(`/api/achats/stock/${boissonId}`), [boissonId])
  return (
    <div className="encadre">
      <Erreur message={erreur} />
      <TableMouvements liste={donnees?.mouvements ?? []} avecBoisson={false} />
    </div>
  )
}

function TableMouvements({ liste, avecBoisson }: { liste: Mouvement[]; avecBoisson: boolean }) {
  if (!liste.length) return <p className="muet">Aucun mouvement enregistré.</p>
  return (
    <table className="tableau">
      <thead><tr><th>Quand</th>{avecBoisson && <th>Boisson</th>}<th>Emplacement</th><th className="droite">Avant</th><th className="droite">Après</th><th className="droite">Écart</th><th>Origine</th><th>Par</th></tr></thead>
      <tbody>
        {liste.map((m) => (
          <tr key={m.id}>
            <td>{formatInstant(m.le)}</td>{avecBoisson && <td>{m.boisson}</td>}<td>{m.emplacement_nom}</td>
            <td className="droite">{m.avant === null ? '—' : nb(m.avant)}</td><td className="droite"><strong>{nb(m.apres)}</strong></td>
            <td className="droite">{m.ecart === null ? '' : `${m.ecart > 0 ? '+' : ''}${nb(m.ecart)}`}</td>
            <td>{m.genre === 'inventaire' ? 'Inventaire' : 'Correction'}{m.motif ? ` – ${m.motif}` : ''}</td>
            <td className="muet">{m.utilisateur}{m.canal === 'chatgpt' ? ' (ChatGPT)' : ''}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Historique() {
  const { donnees, erreur } = useCharger(() => api.get<{ mouvements: Mouvement[]; inventaires: InventaireResume[] }>('/api/achats/stock/historique', { limite: 200 }))
  return (
    <section className="carte">
      <Erreur message={erreur} />
      <h3>Inventaires importés</h3>
      {donnees?.inventaires.length ? (
        <table className="tableau">
          <thead><tr><th>Importé le</th><th>Comptage du</th><th>Source</th><th className="droite">Lignes</th><th className="droite">Quantités changées</th><th>Par</th></tr></thead>
          <tbody>
            {donnees.inventaires.map((i) => (
              <tr key={i.id}>
                <td>{formatInstant(i.cree_le)}</td><td>{i.date_comptage ?? '—'}</td><td>{i.source ?? '—'}</td>
                <td className="droite">{i.nb_lignes}</td><td className="droite">{i.resume.modifiees ?? ''}</td>
                <td className="muet">{i.utilisateur}{i.canal === 'chatgpt' ? ' (ChatGPT)' : ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="muet">Aucun inventaire importé.</p>}
      <h3>Derniers changements</h3>
      <TableMouvements liste={donnees?.mouvements ?? []} avecBoisson />
    </section>
  )
}

// ------------------------------------------------------------------ import

type Candidat = { id: string; nom: string; score?: number; version: number }
type LigneApercu = {
  ligne: number; nom_lu: string | null; emplacement_lu: string | null; quantite_lue: unknown; statut: string; pret: boolean
  boisson: Candidat | null; candidats: Candidat[]; emplacement: string | null; emplacement_nom: string | null
  quantite: number | null; quantite_actuelle: number | null; ecart: number | null; problemes: string[]; unite_differente?: boolean
}
type Apercu = {
  resume: Record<string, number>; lignes: LigneApercu[]
  references_non_comptees: { nombre: number; noms: string[] }; doublons_catalogue: string[][]
}
type Rapport = { deja_importe: boolean; rapport: { lignes: number; modifiees: number; inchangees: number; boissons: number } }

const STATUTS: Record<string, [string, string]> = {
  reconnu: ['vert', 'Prêt'], probable: ['ambre', 'À confirmer'], ambigu: ['ambre', 'Ambigu'], incertain: ['ambre', 'Incertain'],
  inconnu: ['rouge', 'Inconnu'], doublon: ['rouge', 'Doublon'], invalide: ['rouge', 'À corriger'],
}

function ImportInventaire({ emplacements, surFin }: { emplacements: Emplacement[]; surFin: () => void }) {
  const [texte, setTexte] = useState('')
  const [source, setSource] = useState('')
  const [defaut, setDefaut] = useState('')
  const [lignesLues, setLignesLues] = useState<unknown[]>([])
  const [apercu, setApercu] = useState<Apercu | null>(null)
  const [choix, setChoix] = useState<Record<number, string>>({})  // index de ligne → boisson_id ('' = écartée)
  const [cle, setCle] = useState('')
  const [rapport, setRapport] = useState<Rapport | null>(null)
  const [dateComptage, setDateComptage] = useState('')
  const fichier = useRef<HTMLInputElement>(null)
  const action = useAction()

  const lire = async (f: File) => {
    const formulaire = new FormData()
    formulaire.append('fichier', f)
    const r = await fetch('/api/achats/stock/import/lire', { method: 'POST', body: formulaire, credentials: 'same-origin', headers: { 'X-Albert': '1' } })
    const corps = await r.json()
    if (!r.ok) throw new Echec(r.status, corps.erreur)
    return corps.lignes as unknown[]
  }
  const analyser = async (lignes?: unknown[]) => {
    const r = await action.lancer(async () => {
      const l = lignes ?? lignesLues
      const a = await api.post<Apercu>('/api/achats/stock/import/apercu', { lignes: l, emplacement_defaut: defaut || null })
      return { l, a }
    })
    if (!r) return
    setLignesLues(r.l)
    setApercu(r.a)
    setChoix(Object.fromEntries(r.a.lignes.map((l, i) => [i, l.pret && l.boisson ? l.boisson.id : ''])))
    setCle(crypto.randomUUID())
    setRapport(null)
  }
  const depuisTexte = async () => {
    const lignes = await action.lancer(() => lire(new File([texte], 'inventaire.txt', { type: 'text/plain' })))
    if (lignes) { if (!source) setSource('Saisie collée'); analyser(lignes) }
  }
  const depuisFichier = async (f?: File) => {
    if (!f) return
    const lignes = await action.lancer(() => lire(f))
    if (lignes) { setSource(f.name); analyser(lignes) }
  }
  const creer = async (nom: string) => {
    if (await action.lancer(() => api.post('/api/achats/boissons', { nom }))) analyser()
  }
  const versions = useMemo(() => {
    const v: Record<string, number> = {}
    apercu?.lignes.forEach((l) => { if (l.boisson) v[l.boisson.id] = l.boisson.version; l.candidats.forEach((c) => { v[c.id] = c.version }) })
    return v
  }, [apercu])
  const retenues = (apercu?.lignes ?? []).map((l, i) => ({ l, id: choix[i] }))
    .filter(({ l, id }) => id && l.emplacement && l.quantite !== null && !l.unite_differente)
  const confirmer = async () => {
    const r = await action.lancer(() => api.post<Rapport>('/api/achats/stock/import/confirmer', {
      cle_idempotence: cle, source: source || null, date_comptage: dateComptage || null,
      lignes: retenues.map(({ l, id }) => ({ boisson_id: id, emplacement: l.emplacement, quantite: l.quantite, version: versions[id] })),
    }))
    if (r) { setRapport(r); setApercu(null); surFin() }
  }

  return (
    <section className="carte">
      <p className="aide">Un inventaire <strong>remplace</strong> les quantités comptées (boisson × emplacement) ; il ne les additionne pas.
        Les boissons absentes de l'inventaire ne changent pas. Rien n'est enregistré avant « Enregistrer ».</p>
      <div className="ligne-champs">
        <button onClick={() => fichier.current?.click()} disabled={action.enCours}>Choisir un fichier (CSV, PDF, JSON, texte)</button>
        <input ref={fichier} type="file" hidden accept=".csv,.tsv,.txt,.json,.pdf,text/csv,text/plain,application/json,application/pdf"
          onChange={(e) => { depuisFichier(e.target.files?.[0]); e.target.value = '' }} />
        <label className="case">Emplacement si non précisé :
          <select value={defaut} onChange={(e) => setDefaut(e.target.value)}>
            <option value="">— aucun (signaler) —</option>
            {emplacements.map((e) => <option key={e.code} value={e.code}>{e.nom}</option>)}
          </select>
        </label>
        <label className="case">Comptage du <input type="date" value={dateComptage} onChange={(e) => setDateComptage(e.target.value)} /></label>
      </div>
      <textarea rows={5} value={texte} onChange={(e) => setTexte(e.target.value)} className="large"
        placeholder={'Ou coller l\'inventaire, par exemple :\nnom;emplacement;quantité\nChimay Bleue 33cl;Grand bar;12\n— ou une colonne par emplacement : Produit;Grand bar;Réserve Cota;…'} />
      <div className="ligne-champs">
        <button onClick={depuisTexte} disabled={!texte.trim() || action.enCours}>Analyser le texte</button>
        {lignesLues.length > 0 && <button onClick={() => analyser()} disabled={action.enCours}>Relancer l'analyse</button>}
      </div>
      <Erreur message={action.erreur} />
      {rapport && (
        <div className="bandeau info">
          {rapport.deja_importe ? 'Cet inventaire était déjà enregistré : rien n\'a été écrit deux fois.' :
            `Inventaire enregistré : ${rapport.rapport.lignes} ligne(s), ${rapport.rapport.modifiees} quantité(s) changée(s), ${rapport.rapport.boissons} boisson(s).`}
        </div>
      )}
      {apercu && (
        <>
          <div className="puces-filtres">
            {Object.entries(apercu.resume).filter(([k, v]) => k !== 'lignes' && v).map(([k, v]) => (
              <Pastille key={k} couleur={k === 'pretes' ? 'vert' : ['inconnu', 'doublon', 'invalide'].includes(k) ? 'rouge' : 'ambre'}>
                {v} {k === 'pretes' ? 'prête(s)' : (STATUTS[k]?.[1] ?? k).toLowerCase()}
              </Pastille>
            ))}
            <span className="muet">{apercu.references_non_comptees.nombre} boisson(s) non comptée(s) : inchangées.</span>
          </div>
          {apercu.doublons_catalogue.length > 0 && (
            <div className="bandeau attention">Références qui s'écrivent pareil dans l'outil : {apercu.doublons_catalogue.map((g) => g.join(' / ')).join(' ; ')}</div>
          )}
          <div className="defilement">
            <table className="tableau">
              <thead><tr><th>#</th><th>Lu</th><th>Statut</th><th>Boisson retenue</th><th>Emplacement</th><th className="droite">Compté</th><th className="droite">Actuel</th><th>Remarques</th></tr></thead>
              <tbody>
                {apercu.lignes.map((l, i) => {
                  const [couleur, libelle] = STATUTS[l.statut] ?? ['gris', l.statut]
                  const options = [...(l.boisson ? [l.boisson] : []), ...l.candidats.filter((c) => c.id !== l.boisson?.id)]
                  return (
                    <tr key={i} className={choix[i] ? '' : 'inactif'}>
                      <td>{l.ligne}</td>
                      <td>{l.nom_lu}<div className="muet petit">{[l.emplacement_lu, l.quantite_lue].filter((x) => x !== null && x !== undefined).join(' · ')}</div></td>
                      <td><Pastille couleur={couleur}>{libelle}</Pastille></td>
                      <td>
                        {options.length > 0 ? (
                          <select value={choix[i] ?? ''} onChange={(e) => setChoix({ ...choix, [i]: e.target.value })}>
                            <option value="">— ne pas importer —</option>
                            {options.map((c) => <option key={c.id} value={c.id}>{c.nom}{c.score && c.score < 1 ? ` (${Math.round(c.score * 100)} %)` : ''}</option>)}
                          </select>
                        ) : l.statut === 'inconnu' && l.nom_lu ? (
                          <button className="lien" onClick={() => creer(l.nom_lu!)}>Créer « {l.nom_lu} »</button>
                        ) : <span className="muet">—</span>}
                      </td>
                      <td>{l.emplacement_nom ?? <span className="texte-alerte">?</span>}</td>
                      <td className="droite"><strong>{nb(l.quantite)}</strong></td>
                      <td className="droite muet">{l.quantite_actuelle === null ? '—' : nb(l.quantite_actuelle)}</td>
                      <td className="petit">{l.problemes.join(' ')}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <div className="ligne-champs">
            <label className="case">Source <input value={source} onChange={(e) => setSource(e.target.value)} placeholder="ex. inventaire du 20/12" /></label>
            <button className="principal" disabled={!retenues.length || action.enCours} onClick={confirmer}>
              Enregistrer {retenues.length} ligne(s)
            </button>
          </div>
        </>
      )}
    </section>
  )
}
