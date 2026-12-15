// Права отображения; фактическая область доступа определяется сервером.
export const roles = {
  chief: { title: 'Главный врач', sections: ['dashboard', 'registry', 'workload', 'accounts'], export: true },
  head: { title: 'Заведующий отделением', sections: ['dashboard', 'registry', 'workload'], export: true },
  doctor: { title: 'Врач', sections: ['registry', 'workload'], export: false },
  technical: { title: 'Технический специалист', sections: ['norms'], export: false }
};
