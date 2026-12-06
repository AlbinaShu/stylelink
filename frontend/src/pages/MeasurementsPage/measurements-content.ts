export const measurementsVariants = {
  A: {
    tag: 'Шаг 1/3. Фасоны по параметрам',
    breadcrumb: '',
    title: 'Какие фасоны вам подойдут?',
    description: 'Укажите параметры, чтобы получить рекомендации по посадке и фасонам. Регистрация не нужна.',
    action: 'Получить рекомендации',
    unavailable: 'Рекомендации по фигуре пока недоступны. Попробуйте позже.',
  },
  B: {
    tag: 'Параметры',
    breadcrumb: 'Шаг 1 из 3',
    title: 'Начнём подбор с ваших параметров',
    description: 'Укажите рост и объёмы для подбора фасонов и размера. Затем — пожелания и аккаунт, чтобы получить 3 образа.',
    action: 'Далее: повод и бюджет',
    unavailable: 'Выбор повода и бюджета пока недоступен.',
  },
};

export const measurementsFields = [
  { key: 'height', label: 'Рост, см', placeholder: '164' },
  { key: 'chest', label: 'Обхват груди, см', placeholder: '112' },
  { key: 'waist', label: 'Обхват талии, см', placeholder: '94' },
  { key: 'hips', label: 'Обхват бёдер, см', placeholder: '120' },
] as const;

export const shoeFields = [
  { key: 'shoe_size', label: 'Размер обуви (RU)', placeholder: 'Например, 39' },
  { key: 'foot_length', label: 'Длина стопы, см', placeholder: 'Например, 25,5' },
] as const;

export const measurementInstructions = [
  { title: 'Рост', text: 'Измерьте рост без обуви, стоя прямо у стены.' },
  { title: 'Обхват груди', text: 'Проведите сантиметровую ленту горизонтально по наиболее выступающим точкам груди.' },
  { title: 'Обхват талии', text: 'Измерьте обхват в области естественной талии, не втягивая живот.' },
  { title: 'Обхват бёдер', text: 'Проведите ленту горизонтально по наиболее выступающим точкам бёдер.' },
];
