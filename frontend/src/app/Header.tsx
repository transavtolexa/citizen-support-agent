import { useState, type ReactNode } from 'react'
import {
  ArrowLeft,
  ChevronDown,
  CircleHelp,
  LogOut,
  Moon,
  PanelsTopLeft,
  Sun,
  UserRound,
} from 'lucide-react'
import * as Menu from '@radix-ui/react-dropdown-menu'
import { Link } from 'react-router'
import { Mark } from '../shared/Artwork'
import type { Session } from '../shared/contracts'
import { Button, Confirm } from '../shared/ui'
import { useUI } from './store'

export function About({ session }: { session: Session }) {
  return (
    <Confirm
      title="О сервисе"
      description={
        <>
          Налоговый помощник отвечает на вопросы физических лиц по открытым материалам ФНС. Учебный
          сервис не имеет доступа к личным кабинетам и не регистрирует обращения в ФНС. Используйте
          вымышленные сведения.
          <br />
          <br />
          {session.simulation_only
            ? 'Демонстрационный режим без обращений к Cloud.ru.'
            : session.demo
              ? 'Подключён один ключ Cloud.ru. Часть запросов может быть платной.'
              : 'Заданы ключи Cloud.ru для генерации и поиска.'}
          <br />
          {session.knowledge.detail}
        </>
      }
    >
      <Button variant="menu">
        <CircleHelp />О сервисе
      </Button>
    </Confirm>
  )
}

type Props = {
  session: Session
  operator?: boolean
  mobileMenu?: ReactNode
  children?: ReactNode
  onLogout?: () => void
}
export function Header({ session, operator = false, mobileMenu, children, onLogout }: Props) {
  const [open, setOpen] = useState(false)
  const dark = useUI((s) => s.dark)
  const toggle = useUI((s) => s.switchTheme)
  const last = useUI((s) => s.lastChat)
  const themeName = dark ? 'Светлая тема' : 'Тёмная тема'
  const name = operator ? (session.operator ?? 'Войти') : 'Гость'
  return (
    <header>
      {mobileMenu}
      <Link
        to="/"
        className="brand inline-flex items-center"
        aria-label="Налоговый помощник. На главную"
      >
        <Mark />
        <span>
          Налоговый <b>помощник</b>
        </span>
      </Link>
      {session.demo && (
        <span className="tag demo">{session.simulation_only ? 'Демо' : 'Демо + API'}</span>
      )}
      <div className="grow" />
      {operator && (
        <Button asChild id="backToCitizen">
          <Link to={last ? '/chat/' + last : '/'}>
            <ArrowLeft />К чату
          </Link>
        </Button>
      )}
      {children}
      <Button id="theme" variant="icon" aria-label={themeName} title={themeName} onClick={toggle}>
        {dark ? <Sun /> : <Moon />}
      </Button>
      <div className="divider" />
      <Menu.Root open={open} onOpenChange={setOpen}>
        <Menu.Trigger asChild>
          <button className="user" aria-label="Меню профиля">
            <span className="avatar">
              <UserRound />
            </span>
            <span className="ellipsis">{name}</span>
            <ChevronDown />
          </button>
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Content className="dropdown" align="end" sideOffset={10} collisionPadding={12}>
            <div className="pop-text">
              {session.demo ? 'Демонстрационный режим. ' : ''}
              {operator
                ? 'Кабинет оператора'
                : 'История доступна в гостевой сессии этого браузера.'}
              <br />
              {session.knowledge.detail}
            </div>
            {!operator && (
              <Menu.Item asChild>
                <Button variant="menu" asChild>
                  <Link to="/operator">
                    <PanelsTopLeft />
                    Кабинет оператора
                  </Link>
                </Button>
              </Menu.Item>
            )}
            {operator && session.operator && (
              <Menu.Item className="foot-btn" onSelect={onLogout}>
                <LogOut />
                Выйти из кабинета
              </Menu.Item>
            )}
            <Menu.Item asChild onSelect={(event) => event.preventDefault()}>
              <div>
                <About session={session} />
              </div>
            </Menu.Item>
          </Menu.Content>
        </Menu.Portal>
      </Menu.Root>
    </header>
  )
}
