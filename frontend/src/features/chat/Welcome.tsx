import { useState } from 'react'
import { ArrowUpRight, RefreshCw } from 'lucide-react'
import { m, MotionConfig, LazyMotion, domAnimation } from 'motion/react'
import { Assistant } from '../../shared/Artwork'
import { Button } from '../../shared/ui'

const prompts = [
  [
    ['id', 'Как узнать свой ИНН?'],
    ['study', 'Как получить вычет за обучение?'],
    ['doc', 'Как подать 3‑НДФЛ онлайн?'],
    ['wallet', 'Как заплатить налоги онлайн?'],
    ['bell', 'Где найти налоговое уведомление?'],
    ['user', 'Как войти в личный кабинет?'],
  ],
  [
    ['user', 'Не могу войти в личный кабинет'],
    ['doc', 'Где заполнить 3-НДФЛ онлайн?'],
    ['wallet', 'Почему не пришёл возврат налога?'],
    ['study', 'Какие документы нужны для вычета?'],
    ['id', 'Где проверить свой ИНН?'],
    ['bell', 'Не пришло уведомление. Что делать?'],
  ],
] as const

export default function Welcome({ ask }: { ask: (question: string) => void }) {
  const [other, setOther] = useState(false)
  return (
    <div className="scroller">
      <div id="home">
        <div className="hero">
          <div className="greeting">
            <h1>
              Здравствуйте!<span>Чем могу помочь?</span>
            </h1>
            <p>
              Отвечу на вопросы о налогах и подскажу,
              <br /> где найти нужный сервис ФНС.
            </p>
          </div>
          <Assistant />
        </div>
        <div className="row questions-title">
          <h2>Популярные вопросы</h2>
          <Button
            variant="link"
            id="shuffle"
            aria-label="Другие вопросы"
            onClick={() => setOther(!other)}
          >
            <RefreshCw />
            Другие вопросы
          </Button>
        </div>
        <MotionConfig reducedMotion="user">
          <LazyMotion strict features={domAnimation}>
            <div className="suggestions">
              {prompts[other ? 1 : 0].map(([key, q], idx) => (
                <m.button
                  key={q}
                  className="prompt"
                  initial={{ opacity: 0, y: 5 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.18, delay: idx * 0.025 }}
                  onClick={() => ask(q)}
                >
                  <svg className="topic-art" aria-hidden="true">
                    <use href={'#pic-' + key} />
                  </svg>
                  <ArrowUpRight />
                  <span>{q}</span>
                </m.button>
              ))}
            </div>
          </LazyMotion>
        </MotionConfig>
      </div>
    </div>
  )
}
