#ifndef ZEPHYR_KERNEL_H_
#define ZEPHYR_KERNEL_H_

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define STRUCT_SECTION_ITERABLE(type, name) \
	struct type name __attribute__((section("._" #type ".static." #name), used))
#define CONTAINER_OF(ptr, type, field) ((type *)(((char *)(ptr)) - offsetof(type, field)))

typedef struct {
	int64_t ticks;
} k_timeout_t;

#define K_MSEC(ms) ((k_timeout_t){(ms) * 10})
#define K_NO_WAIT ((k_timeout_t){0})
#define K_FOREVER ((k_timeout_t){-1})

typedef struct {
	void *head;
	void *tail;
} _wait_q_t;

typedef struct {
	void *next;
} sys_snode_t;

struct k_thread {
	void *next;
	uint32_t state;
	int prio;
	void *stack;
	uint32_t regs[8];
};

typedef struct k_thread *k_tid_t;
typedef struct {
	uint8_t data;
} k_thread_stack_t;
typedef void (*k_thread_entry_t)(void *p1, void *p2, void *p3);

#define K_THREAD_STACK_DEFINE(sym, size) \
	k_thread_stack_t sym[size] __attribute__((section(".noinit." #sym), aligned(8)))

struct _static_thread_data {
	struct k_thread *init_thread;
	k_thread_stack_t *init_stack;
	unsigned int init_stack_size;
	k_thread_entry_t init_entry;
	void *init_p1;
	void *init_p2;
	void *init_p3;
	int init_prio;
	uint32_t init_options;
	const char *init_name;
	k_timeout_t init_delay;
};

#define K_THREAD_DEFINE(name, stack_size, entry, p1, p2, p3, prio, options, delay) \
	K_THREAD_STACK_DEFINE(_k_thread_stack_##name, stack_size); \
	struct k_thread _k_thread_obj_##name; \
	const struct _static_thread_data _k_thread_data_##name \
		__attribute__((section(".__static_thread_data.static._k_thread_data_" #name), used)) = { \
		.init_thread = &_k_thread_obj_##name, \
		.init_stack = _k_thread_stack_##name, \
		.init_stack_size = stack_size, \
		.init_entry = (k_thread_entry_t)entry, \
		.init_p1 = p1, \
		.init_p2 = p2, \
		.init_p3 = p3, \
		.init_prio = prio, \
		.init_options = options, \
		.init_name = #name, \
		.init_delay = {delay}, \
	}; \
	const k_tid_t name = &_k_thread_obj_##name

k_tid_t z_impl_k_thread_create(struct k_thread *new_thread, k_thread_stack_t *stack, size_t stack_size,
			       k_thread_entry_t entry, void *p1, void *p2, void *p3, int prio, uint32_t options,
			       k_timeout_t delay);

static inline k_tid_t k_thread_create(struct k_thread *new_thread, k_thread_stack_t *stack, size_t stack_size,
				      k_thread_entry_t entry, void *p1, void *p2, void *p3, int prio,
				      uint32_t options, k_timeout_t delay)
{
	return z_impl_k_thread_create(new_thread, stack, stack_size, entry, p1, p2, p3, prio, options, delay);
}

int64_t z_impl_k_uptime_ticks(void);

static inline int64_t k_uptime_ticks(void)
{
	return z_impl_k_uptime_ticks();
}

int32_t z_impl_k_sleep(k_timeout_t timeout);

static inline int32_t k_sleep(k_timeout_t timeout)
{
	return z_impl_k_sleep(timeout);
}

struct k_msgq {
	_wait_q_t wait_q;
	uint32_t lock;
	size_t msg_size;
	uint32_t max_msgs;
	char *buffer_start;
	char *buffer_end;
	char *read_ptr;
	char *write_ptr;
	uint32_t used_msgs;
	uint8_t flags;
};

#define K_MSGQ_DEFINE(q_name, q_msg_size, q_max_msgs, q_align) \
	static char __attribute__((aligned(q_align))) _k_fifo_buf_##q_name[(q_max_msgs) * (q_msg_size)]; \
	STRUCT_SECTION_ITERABLE(k_msgq, q_name) = { \
		.msg_size = q_msg_size, \
		.max_msgs = q_max_msgs, \
		.buffer_start = _k_fifo_buf_##q_name, \
		.buffer_end = _k_fifo_buf_##q_name + (q_max_msgs) * (q_msg_size), \
		.read_ptr = _k_fifo_buf_##q_name, \
		.write_ptr = _k_fifo_buf_##q_name, \
	}

int z_impl_k_msgq_put(struct k_msgq *msgq, const void *data, k_timeout_t timeout);
int z_impl_k_msgq_get(struct k_msgq *msgq, void *data, k_timeout_t timeout);

static inline int k_msgq_put(struct k_msgq *msgq, const void *data, k_timeout_t timeout)
{
	return z_impl_k_msgq_put(msgq, data, timeout);
}

static inline int k_msgq_get(struct k_msgq *msgq, void *data, k_timeout_t timeout)
{
	return z_impl_k_msgq_get(msgq, data, timeout);
}

struct k_sem {
	_wait_q_t wait_q;
	unsigned int count;
	unsigned int limit;
};

#define K_SEM_DEFINE(name, initial_count, count_limit) \
	STRUCT_SECTION_ITERABLE(k_sem, name) = { \
		.count = initial_count, \
		.limit = count_limit, \
	}

void z_impl_k_sem_give(struct k_sem *sem);
int z_impl_k_sem_take(struct k_sem *sem, k_timeout_t timeout);
void z_impl_k_sem_reset(struct k_sem *sem);

static inline void k_sem_give(struct k_sem *sem)
{
	z_impl_k_sem_give(sem);
}

static inline int k_sem_take(struct k_sem *sem, k_timeout_t timeout)
{
	return z_impl_k_sem_take(sem, timeout);
}

static inline void k_sem_reset(struct k_sem *sem)
{
	z_impl_k_sem_reset(sem);
}

struct k_work;
typedef void (*k_work_handler_t)(struct k_work *work);

struct k_work {
	sys_snode_t node;
	k_work_handler_t handler;
	void *queue;
	uint32_t flags;
};

struct _timeout {
	sys_snode_t node;
	void *fn;
	int64_t dticks;
};

struct k_work_delayable {
	struct k_work work;
	struct _timeout timeout;
	void *queue;
};

struct k_work_q {
	struct k_thread thread;
	sys_snode_t pending;
	uint32_t flags;
};

#define K_WORK_DEFINE(work_name, work_handler) struct k_work work_name = {.handler = work_handler}
#define K_WORK_DELAYABLE_DEFINE(work_name, work_handler) \
	struct k_work_delayable work_name = {.work = {.handler = work_handler}}

int k_work_submit(struct k_work *work);
int k_work_schedule(struct k_work_delayable *dwork, k_timeout_t delay);
void k_work_queue_start(struct k_work_q *queue, k_thread_stack_t *stack, size_t stack_size, int prio,
			const void *cfg);

static inline struct k_work_delayable *k_work_delayable_from_work(struct k_work *work)
{
	return CONTAINER_OF(work, struct k_work_delayable, work);
}

struct k_timer;
typedef void (*k_timer_expiry_t)(struct k_timer *timer);
typedef void (*k_timer_stop_t)(struct k_timer *timer);

struct k_timer {
	struct _timeout timeout;
	_wait_q_t wait_q;
	k_timer_expiry_t expiry_fn;
	k_timer_stop_t stop_fn;
	k_timeout_t period;
	uint32_t status;
	void *user_data;
};

#define K_TIMER_DEFINE(name, expiry, stop) \
	STRUCT_SECTION_ITERABLE(k_timer, name) = { \
		.expiry_fn = expiry, \
		.stop_fn = stop, \
	}

void z_impl_k_timer_start(struct k_timer *timer, k_timeout_t duration, k_timeout_t period);

static inline void k_timer_start(struct k_timer *timer, k_timeout_t duration, k_timeout_t period)
{
	z_impl_k_timer_start(timer, duration, period);
}

void z_setup_new_thread(struct k_thread *new_thread, k_thread_stack_t *stack, size_t stack_size,
			k_thread_entry_t entry, void *p1, void *p2, void *p3, int prio, uint32_t options,
			const char *name);

#endif
