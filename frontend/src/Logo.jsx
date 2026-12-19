export default function Logo({ inverse = false }) {
  return (
    <span className={'cm-brand' + (inverse ? ' cm-inverse' : '')}>
      <img width="36" height="36" src="/mark.svg" alt="" />
      CodeMind<span>AI</span>
    </span>
  )
}
