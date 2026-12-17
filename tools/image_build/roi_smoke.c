/* Observe functional ROI reachability and dynamic application instructions. */
#include <qemu-plugin.h>
#include <glib.h>
#include <inttypes.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

static uint64_t begin_pc;
static uint64_t end_pc;
static uint64_t app_begin;
static uint64_t app_end;
static atomic_uint_fast64_t start_hits;
static atomic_uint_fast64_t end_hits;
static atomic_bool active;
/* Each vCPU owns its counter pair. QEMU serializes callbacks within a vCPU. */
static uint64_t roi_count[2];
static uint64_t all_count[2];
static const char *output;

static void instruction(unsigned hart, void *userdata)
{
    uint64_t pc = (uint64_t)(uintptr_t)userdata;
    if (hart >= 2) {
        return;
    }
    if (pc == begin_pc) {
        atomic_fetch_add(&start_hits, 1);
        atomic_store(&active, true);
        fprintf(stderr, "WORKFLOW_ROI_ENTER hart=%u pc=0x%" PRIx64 "\n", hart, pc);
    }
    if (pc == end_pc) {
        atomic_fetch_add(&end_hits, 1);
        atomic_store(&active, false);
        fprintf(stderr, "WORKFLOW_ROI_EXIT hart=%u pc=0x%" PRIx64 "\n", hart, pc);
    }
    ++all_count[hart];
    if (atomic_load(&active)) {
        ++roi_count[hart];
    }
}

static void translate(struct qemu_plugin_tb *tb, void *userdata)
{
    for (size_t index = 0; index < qemu_plugin_tb_n_insns(tb); ++index) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, index);
        uint64_t pc = qemu_plugin_insn_vaddr(insn);
        if (pc >= app_begin && pc < app_end) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, instruction, QEMU_PLUGIN_CB_NO_REGS,
                                                  (void *)(uintptr_t)pc);
        }
    }
}

static void finish(void *userdata)
{
    FILE *stream = fopen(output, "wx");
    if (!stream) {
        perror("ROI receipt");
        return;
    }
    fprintf(stream,
            "{\"scope\":\"functional ROI entry/exit and dynamic application callback counts\","
            "\"start_pc\":\"0x%" PRIx64 "\",\"end_pc\":\"0x%" PRIx64 "\","
            "\"start_hits\":%" PRIuFAST64 ",\"end_hits\":%" PRIuFAST64 ","
            "\"active_at_exit\":%s,"
            "\"roi_application_callbacks_by_hart\":[%" PRIu64 ",%" PRIu64 "],"
            "\"all_application_callbacks_by_hart\":[%" PRIu64 ",%" PRIu64 "]}\n",
            begin_pc, end_pc, atomic_load(&start_hits), atomic_load(&end_hits),
            atomic_load(&active) ? "true" : "false", roi_count[0], roi_count[1],
            all_count[0], all_count[1]);
    fclose(stream);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info,
                                          int argc, char **argv)
{
    for (int index = 0; index < argc; ++index) {
        char **pair = g_strsplit(argv[index], "=", 2);
        if (!pair[0] || !pair[1]) {
            g_strfreev(pair);
            return -1;
        }
        if (strcmp(pair[0], "begin") == 0) {
            begin_pc = strtoull(pair[1], NULL, 0);
        } else if (strcmp(pair[0], "end") == 0) {
            end_pc = strtoull(pair[1], NULL, 0);
        } else if (strcmp(pair[0], "lo") == 0) {
            app_begin = strtoull(pair[1], NULL, 0);
        } else if (strcmp(pair[0], "hi") == 0) {
            app_end = strtoull(pair[1], NULL, 0);
        } else if (strcmp(pair[0], "out") == 0) {
            output = g_strdup(pair[1]);
        } else {
            g_strfreev(pair);
            return -1;
        }
        g_strfreev(pair);
    }
    if (!output || begin_pc < app_begin || begin_pc >= app_end ||
        end_pc < app_begin || end_pc >= app_end || begin_pc == end_pc) {
        return -1;
    }
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate, NULL);
    qemu_plugin_register_atexit_cb(id, finish, NULL);
    return 0;
}
