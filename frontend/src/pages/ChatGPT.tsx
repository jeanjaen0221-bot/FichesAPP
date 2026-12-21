import { Fragment, useState } from 'react'
import { api, formatInstant } from '../api'
import { EnTete, Erreur, Pastille, useAction, useCharger } from '../composants/ui'

type Infos = {
  url_connecteur: string
  autorise: boolean
  droits: { cle: string; libelle: string }[]
  connexions: Connexion[]
}
type Connexion = { id: string; utilisateur: string; application: string; droits: string[]; droits_disponibles: string[]; proprietaire: boolean; cree_le: string; derniere_utilisation: string | null; revoquee: boolean }

export default function ChatGPT() {
  const { donnees: i, erreur, recharger } = useCharger(() => api.get<Infos>('/api/chatgpt'))
  const action = useAction()
  const [edition, setEdition] = useState<string | null>(null)
  const revoquer = async (id: string) => {
    if (!window.confirm('Couper cette connexion ChatGPT ?')) return
    if (await action.lancer(() => api.post(`/api/chatgpt/connexions/${id}/revoquer`))) recharger()
  }
  if (!i) return <Erreur message={erreur} />
  const libelles = Object.fromEntries(i.droits.map((d) => [d.cle, d.libelle]))
  const aCompleter = i.connexions.filter((c) => c.proprietaire && !c.revoquee && c.droits_disponibles.length)
  return (
    <>
      <EnTete titre="ChatGPT" sousTitre="ChatGPT agit en votre nom, avec les mêmes règles que le site. Tout ce qu'il fait apparaît dans l'historique." />
      <Erreur message={action.erreur} />
      <section className="carte">
        <h2>Connecter ChatGPT</h2>
        {!i.autorise && <div className="bandeau attention">Votre compte n'a pas le droit « Connecter ChatGPT » : le demander à un administrateur.</div>}
        <ol className="etapes simples">
          <li>Dans ChatGPT, ajouter un connecteur personnalisé (serveur MCP distant).</li>
          <li>Adresse du serveur MCP : <code>{i.url_connecteur}</code> — authentification : OAuth.</li>
          <li>ChatGPT ouvre la page de connexion du restaurant : se connecter et choisir les droits accordés.</li>
        </ol>
        <h3>Droits possibles</h3>
        <ul className="liste">{i.droits.map((d) => <li key={d.cle}><code>{d.cle}</code> — {d.libelle}</li>)}</ul>
        <p className="aide">Jamais possible pour ChatGPT : valider ou transmettre un devis, modifier un prix ou une formule, supprimer, confirmer une réservation sans preuve (Gmail ou Zenchef), passer une fiche en « réalisée », écrire au client. Il peut confirmer avec preuve, finaliser après validation de l'équipe et rouvrir une fiche finale.</p>
      </section>
      <section className="carte">
        <h2>Connexions</h2>
        {aCompleter.length > 0 && (
          <div className="bandeau info">
            Droits disponibles non accordés à votre connexion : {[...new Set(aCompleter.flatMap((c) => c.droits_disponibles))].map((d) => <code key={d}>{d}</code>)}.
            Pour les accorder : « Modifier les droits » ci-dessous, ou reconnecter ChatGPT en les cochant.
          </div>
        )}
        <table className="tableau">
          <thead><tr><th>Compte</th><th>Application</th><th>Droits</th><th>Créée</th><th>Dernière utilisation</th><th /></tr></thead>
          <tbody>
            {i.connexions.map((c) => (
              <Fragment key={c.id}>
                <tr className={c.revoquee ? 'inactif' : ''}>
                  <td>{c.utilisateur}</td>
                  <td>{c.application}</td>
                  <td>{c.droits.filter((d) => d !== 'offline_access').map((d) => <Pastille key={d} couleur="violet">{d}</Pastille>)}</td>
                  <td>{formatInstant(c.cree_le)}</td>
                  <td>{formatInstant(c.derniere_utilisation)}</td>
                  <td>{c.revoquee ? 'coupée' : (
                    <>
                      <button onClick={() => setEdition(edition === c.id ? null : c.id)}>Modifier les droits</button>{' '}
                      <button className="danger" onClick={() => revoquer(c.id)}>Couper</button>
                    </>
                  )}</td>
                </tr>
                {edition === c.id && !c.revoquee && (
                  <tr><td colSpan={6}>
                    <EditionDroits connexion={c} libelles={libelles} surFin={() => { setEdition(null); recharger() }} />
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        {i.connexions.length === 0 && <p className="muet">Aucune connexion.</p>}
      </section>
    </>
  )
}

function EditionDroits({ connexion, libelles, surFin }: { connexion: Connexion; libelles: Record<string, string>; surFin: () => void }) {
  const [choisis, setChoisis] = useState<string[]>(connexion.droits.filter((d) => d in libelles))
  const [motDePasse, setMotDePasse] = useState('')
  const action = useAction()
  const ajoutes = choisis.filter((d) => !connexion.droits.includes(d))
  const basculer = (d: string) => setChoisis(choisis.includes(d) ? choisis.filter((x) => x !== d) : [...choisis, d])
  const enregistrer = async () => {
    if (await action.lancer(() => api.put(`/api/chatgpt/connexions/${connexion.id}/droits`, { droits: choisis, mot_de_passe: motDePasse || undefined }))) surFin()
  }
  return (
    <div className="encadre droits-connexion">
      {Object.entries(libelles).map(([cle, libelle]) => {
        const accorde = connexion.droits.includes(cle)
        const bloque = cle === 'lecture' || (!accorde && !connexion.proprietaire)
        return (
          <label key={cle}>
            <input type="checkbox" checked={choisis.includes(cle)} disabled={bloque} onChange={() => basculer(cle)} />
            <span><code>{cle}</code> — {libelle}{!accorde && <span className="muet"> (non accordé)</span>}</span>
          </label>
        )
      })}
      {!connexion.proprietaire && <p className="aide">Vous pouvez retirer des droits à cette connexion ; seul son propriétaire ({connexion.utilisateur}) peut en ajouter.</p>}
      {ajoutes.length > 0 && (
        <div className="ligne-champs">
          <span>Accorder {ajoutes.join(', ')} à ChatGPT : confirmez avec votre mot de passe</span>
          <input type="password" autoComplete="current-password" value={motDePasse} onChange={(e) => setMotDePasse(e.target.value)} />
        </div>
      )}
      <Erreur message={action.erreur} />
      <div className="ligne-champs">
        <button className="principal" disabled={action.enCours || (ajoutes.length > 0 && !motDePasse)} onClick={enregistrer}>Enregistrer les droits</button>
        <span className="aide">Effet immédiat, sans reconnecter ChatGPT. Chaque changement est noté dans le journal.</span>
      </div>
    </div>
  )
}
