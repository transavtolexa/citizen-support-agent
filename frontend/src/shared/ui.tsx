import { type ComponentProps, type ReactNode, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Slot } from '@radix-ui/react-slot'
import { type VariantProps, cva } from 'class-variance-authority'
import { clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { LoaderCircle } from 'lucide-react'
import { errorText } from './api'

const buttonVariants = cva('disabled:pointer-events-none', {
  variants: {
    variant: {
      default: 'btn',
      primary: 'btn primary',
      danger: 'btn negative',
      link: 'light-btn',
      icon: 'square',
      menu: 'foot-btn',
      send: 'send',
    },
    size: { default: '', sm: 'small' },
  },
  defaultVariants: { variant: 'default', size: 'default' },
})

type ButtonProps = ComponentProps<'button'> &
  VariantProps<typeof buttonVariants> & { asChild?: boolean }

export function Button({ className, asChild, variant, size, ...props }: ButtonProps) {
  const Component = asChild ? Slot : 'button'
  return (
    <Component
      data-slot="button"
      className={twMerge(clsx(buttonVariants({ variant, size }), className))}
      {...props}
    />
  )
}

type ConfirmProps = {
  title: string
  description: ReactNode
  confirm?: string
  children: ReactNode
  onConfirm?: () => void
}

export function Confirm({ title, description, confirm, children, onConfirm }: ConfirmProps) {
  const [open, setOpen] = useState(false)
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger asChild>{children}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-overlay fixed inset-0 z-30" />
        <Dialog.Content className="modal fixed left-1/2 top-1/2 z-40 -translate-x-1/2 -translate-y-1/2 w-full">
          <Dialog.Title>{title}</Dialog.Title>
          <Dialog.Description>{description}</Dialog.Description>
          <div className="actions row">
            {confirm && (
              <Dialog.Close asChild>
                <Button>Отмена</Button>
              </Dialog.Close>
            )}
            <Dialog.Close asChild>
              <Button variant="primary" onClick={onConfirm}>
                {confirm ?? 'Понятно'}
              </Button>
            </Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export function Loading({ children = 'Загружаю…' }: { children?: ReactNode }) {
  return (
    <div role="status" className="loading justify-center pt-3">
      <LoaderCircle />
      {children}
    </div>
  )
}

export function ErrorNote({
  error,
  retry,
  children,
}: {
  error: unknown
  retry?: () => void
  children?: ReactNode
}) {
  return (
    <div className="note error" role="alert">
      {errorText(error)}
      {retry && (
        <Button size="sm" onClick={retry}>
          Повторить
        </Button>
      )}
      {children}
    </div>
  )
}
