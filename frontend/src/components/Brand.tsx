import { str } from '../i18n'
import majlisLogo from '../assets/majlis-logo.svg'

/**
 * Majlis lockup shared by the header, footer, and auth surfaces: the
 * transparent vector logo paired with the Arabic wordmark مجلس and the
 * small Latin MAJLIS line underneath.
 */
export function BrandLockup() {
  return (
    <>
      <img src={majlisLogo} alt="" width={36} height={36} className="brand__mark" />
      <span className="brand__type">
        <span className="brand__word">{str.appName}</span>
        <span className="brand__latin">{str.appNameLatin}</span>
      </span>
    </>
  )
}
