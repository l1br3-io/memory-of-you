// The page without a token: one sentence, where the form is. The page sends
// nothing until the owner opens it with `just open`, or with the address
// `just link` prints, either of which hands over a ticket.
export function LockedView() {
  return (
    <p className="locked" role="status">
      This page opens with just open, or with the address that just link prints.
    </p>
  )
}
