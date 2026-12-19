/*
 * Zebra dataplane plugin for Forwarding Plane Manager (FPM) using netlink.
 *
 * Copyright (C) 2019 Network Device Education Foundation, Inc. ("NetDEF")
 *                    Rafael Zalamena
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program; see the file COPYING; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin St, Fifth Floor, Boston, MA 02110-1301 USA
 */

#ifdef HAVE_CONFIG_H
#include "config.h" /* Include this explicitly */
#endif

#include <arpa/inet.h>
#include <linux/seg6_iptunnel.h>
#include <linux/nexthop.h>
#include <linux/lwtunnel.h>
#include <linux/mpls_iptunnel.h>

#include <sys/types.h>
#include <sys/socket.h>

#include <errno.h>
#include <string.h>

#include "lib/zebra.h"
#include "lib/lib_errors.h"
#include "zebra/zebra_errors.h"
#include <linux/rtnetlink.h>
#include <linux/neighbour.h>
#include "lib/json.h"
#include "lib/jhash.h"
#include "lib/libfrr.h"
#include "lib/frratomic.h"
#include "lib/command.h"
#include "lib/memory.h"
#include "lib/network.h"
#include "lib/netlink_parser.h"
#include "lib/ns.h"
#include "lib/frr_pthread.h"
#include "lib/termtable.h"
#include "zebra/debug.h"
#include "zebra/interface.h"
#include "zebra/zebra_dplane.h"
#include "zebra/zebra_mpls.h"
#include "zebra/zebra_router.h"
#include "zebra/zebra_ns.h"
#include "zebra/zebra_vxlan_private.h"
#include "zebra/zebra_vxlan.h"
#include "zebra/zebra_evpn.h"
#include "zebra/zebra_evpn_mac.h"
#include "zebra/zebra_evpn_mh.h"
#include "zebra/zebra_neigh.h"
#include "zebra/kernel_netlink.h"
#include "zebra/rt_netlink.h"
#include "zebra/debug.h"
#include "zebra/zebra_srv6.h"
#include "fpm/fpm.h"
#include "fpm_mac.h"
#include "lib/srv6.h"
#include "lib/vrf.h"
#include <nexthopgroup/c-api/nexthopgroup_capi.h>

/*
 * SONiC-private top-level RTA carrying BGP PIC backup nexthops on the FPM
 * wire. Numbered well above the kernel's RTA_MAX so it can't collide with
 * future kernel additions. The decoder side (fpmsyncd) must use the same
 * value; changes here MUST be reflected there.
 *
 * Each backup is a struct rtnexthop with the regular IP fields (gateway,
 * ifindex, weight, onlink). An SRv6 backup also carries a nested
 * RTA_ENCAP_TYPE=FPM_ROUTE_ENCAP_SRV6 block with its encap source and SID,
 * the same attributes an SRv6 steer route uses.
 */
#define FPM_RTA_BACKUP_NH 200

_Static_assert(FPM_RTA_BACKUP_NH > RTA_MAX,
	       "FPM_RTA_BACKUP_NH collides with the kernel RTA space; move it higher");

#define SOUTHBOUND_DEFAULT_ADDR INADDR_LOOPBACK
#define SOUTHBOUND_DEFAULT_PORT 2620
#define SEG6_SEGMENT_NAME_LEN 64
/**
 * FPM header:
 * {
 *   version: 1 byte (always 1),
 *   type: 1 byte (1 for netlink, 2 protobuf),
 *   len: 2 bytes (network order),
 * }
 *
 * This header is used with any format to tell the users how many bytes to
 * expect.
 */
#define FPM_HEADER_SIZE 4

/* Room for the largest message fpm_nl_enqueue() encodes. */
#define DPLANE_FPM_NL_BUF_SIZE 65536

/* Default SRv6 SID format values */
#define DEFAULT_SRV6_LOCALSID_FORMAT_BLOCK_LEN 32
#define DEFAULT_SRV6_LOCALSID_FORMAT_NODE_LEN 16
#define DEFAULT_SRV6_LOCALSID_FORMAT_FUNCTION_LEN 16
#define DEFAULT_SRV6_LOCALSID_FORMAT_ARGUMENT_LEN 0

/*
 * Time in seconds that if the other end is not responding
 * something terrible has gone wrong.  Let's fix that.
 */
#define DPLANE_FPM_NL_WEDGIE_TIME 15

/**
 * Custom Netlink TLVs
*/

/* Custom Netlink message types */
enum custom_nlmsg_types {
	RTM_NEWSRV6LOCALSID		= 1000,
	RTM_DELSRV6LOCALSID		= 1001,
	RTM_NEWPICCONTEXT		= 2000,
	RTM_DELPICCONTEXT		= 2001,
	RTM_NEWSRV6VPNROUTE		= 3000,
	RTM_DELSRV6VPNROUTE		= 3001,
	RTM_NEWSIDLIST			= 4000,
	RTM_DELSIDLIST			= 4001,
};

/* Custom Netlink attribute types */
enum custom_rtattr_encap {
	FPM_ROUTE_ENCAP_SRV6		= 101,
};

enum custom_rtattr_srv6_localsid {
	FPM_SRV6_LOCALSID_UNSPEC			= 0,
	FPM_SRV6_LOCALSID_SID_VALUE			= 1,
	FPM_SRV6_LOCALSID_FORMAT			= 2,
	FPM_SRV6_LOCALSID_ACTION			= 3,
	FPM_SRV6_LOCALSID_VRFNAME			= 4,
	FPM_SRV6_LOCALSID_NH6				= 5,
	FPM_SRV6_LOCALSID_NH4				= 6,
	FPM_SRV6_LOCALSID_IIF				= 7,
	FPM_SRV6_LOCALSID_OIF				= 8,
	FPM_SRV6_LOCALSID_BPF				= 9,
	FPM_SRV6_LOCALSID_SIDLIST			= 10,
	FPM_SRV6_LOCALSID_ENCAP_SRC_ADDR	= 11,
	FPM_SRV6_LOCALSID_IFNAME			= 12,
};

enum custom_rtattr_encap_srv6 {
	FPM_ROUTE_ENCAP_SRV6_ENCAP_UNSPEC		= 0,
	FPM_ROUTE_ENCAP_SRV6_VPN_SID			= 1,
	FPM_ROUTE_ENCAP_SRV6_ENCAP_SRC_ADDR		= 2,
	FPM_ROUTE_ENCAP_SRV6_PIC_ID			= 3,
	FPM_ROUTE_ENCAP_SRV6_NH_ID  			= 4,
	FPM_ROUTE_ENCAP_SRV6_ENCAP_SIDLIST_NAME		= 5,
	FPM_ROUTE_ENCAP_SRV6_ENCAP_SIDLIST_LEN		= 6,
	FPM_ROUTE_ENCAP_SRV6_ENCAP_SIDLIST		= 7,
};

enum custom_rtattr_srv6_localsid_format {
	FPM_SRV6_LOCALSID_FORMAT_UNSPEC			= 0,
	FPM_SRV6_LOCALSID_FORMAT_BLOCK_LEN		= 1,
	FPM_SRV6_LOCALSID_FORMAT_NODE_LEN		= 2,
	FPM_SRV6_LOCALSID_FORMAT_FUNC_LEN		= 3,
	FPM_SRV6_LOCALSID_FORMAT_ARG_LEN		= 4,
};

enum custom_rtattr_srv6_localsid_action {
	FPM_SRV6_LOCALSID_ACTION_UNSPEC				= 0,
	FPM_SRV6_LOCALSID_ACTION_END				= 1,
	FPM_SRV6_LOCALSID_ACTION_END_X				= 2,
	FPM_SRV6_LOCALSID_ACTION_END_T				= 3,
	FPM_SRV6_LOCALSID_ACTION_END_DX2			= 4,
	FPM_SRV6_LOCALSID_ACTION_END_DX6			= 5,
	FPM_SRV6_LOCALSID_ACTION_END_DX4			= 6,
	FPM_SRV6_LOCALSID_ACTION_END_DT6			= 7,
	FPM_SRV6_LOCALSID_ACTION_END_DT4			= 8,
	FPM_SRV6_LOCALSID_ACTION_END_DT46			= 9,
	FPM_SRV6_LOCALSID_ACTION_B6_ENCAPS			= 10,
	FPM_SRV6_LOCALSID_ACTION_B6_ENCAPS_RED		= 11,
	FPM_SRV6_LOCALSID_ACTION_B6_INSERT			= 12,
	FPM_SRV6_LOCALSID_ACTION_B6_INSERT_RED		= 13,
	FPM_SRV6_LOCALSID_ACTION_UN					= 14,
	FPM_SRV6_LOCALSID_ACTION_UA					= 15,
	FPM_SRV6_LOCALSID_ACTION_UDX2				= 16,
	FPM_SRV6_LOCALSID_ACTION_UDX6				= 17,
	FPM_SRV6_LOCALSID_ACTION_UDX4				= 18,
	FPM_SRV6_LOCALSID_ACTION_UDT6				= 19,
	FPM_SRV6_LOCALSID_ACTION_UDT4				= 20,
	FPM_SRV6_LOCALSID_ACTION_UDT46				= 21,
};

static const char *prov_name = "dplane_fpm_sonic";

static atomic_bool fpm_cleaning_up;

struct fpm_nl_ctx {
	/* data plane connection. */
	int socket;
	bool disabled;
	bool connecting;
	bool use_nhg;
	bool use_route_replace;
	struct sockaddr_storage addr;

	/* data plane buffers. */
	struct stream *ibuf;
	struct stream *obuf;
	pthread_mutex_t obuf_mutex;
	/* Bumped under obuf_mutex each time fpm_reconnect() drops obuf. */
	uint32_t pin_session;
	uint32_t obuf_session;

	/*
	 * data plane context queue:
	 * When a FPM server connection becomes a bottleneck, we must keep the
	 * data plane contexts until we get a chance to process them.
	 */
	struct dplane_ctx_list_head ctxqueue;
	pthread_mutex_t ctxqueue_mutex;

	/* data plane events. */
	struct zebra_dplane_provider *prov;
	struct frr_pthread *fthread;
	struct event *t_connect;
	struct event *t_read;
	struct event *t_write;
	struct event *t_event;
	struct event *t_nhg;
	struct event *t_dequeue;
	struct event *t_wedged;

	/* zebra events. */
	struct event *t_lspreset;
	struct event *t_lspwalk;
	struct event *t_nhgreset;
	struct event *t_nhgwalk;
	struct event *t_ribreset;
	struct event *t_ribwalk;
	struct event *t_rmacreset;
	struct event *t_rmacwalk;
	struct event *t_pinwalk;	/* MAC pin replay, see fpm_pin_replay() */
	struct event *t_brportwalk;	/* see fpm_br_port_replay() */
	struct event *t_remmacwalk;	/* see fpm_rem_mac_replay() */

	/* Statistic counters. */
	struct {
		/* Amount of bytes read into ibuf. */
		_Atomic uint32_t bytes_read;
		/* Amount of bytes written from obuf. */
		_Atomic uint32_t bytes_sent;
		/* Output buffer current usage. */
		_Atomic uint32_t obuf_bytes;
		/* Output buffer peak usage. */
		_Atomic uint32_t obuf_peak;

		/* Amount of connection closes. */
		_Atomic uint32_t connection_closes;
		/* Amount of connection errors. */
		_Atomic uint32_t connection_errors;

		/* Amount of user configurations: FNE_RECONNECT. */
		_Atomic uint32_t user_configures;
		/* Amount of user disable requests: FNE_DISABLE. */
		_Atomic uint32_t user_disables;

		/* Amount of data plane context processed. */
		_Atomic uint32_t dplane_contexts;
		/* Peak amount of data plane contexts enqueued. */
		_Atomic uint32_t ctxqueue_len_peak;

		/* Amount of buffer full events. */
		_Atomic uint32_t buffer_full;
	} counters;
} *gfnc;

struct seg6_iptunnel_encap_pri {
	int mode;
	char segment_name[SEG6_SEGMENT_NAME_LEN];
	struct in6_addr src;
	struct ipv6_sr_hdr srh[0];
};

enum fpm_nl_events {
	/* Ask for FPM to reconnect the external server. */
	FNE_RECONNECT,
	/* Disable FPM. */
	FNE_DISABLE,
	/* Reset counters. */
	FNE_RESET_COUNTERS,
	/* Toggle next hop group feature. */
	FNE_TOGGLE_NHG,
	/* Reconnect request by our own code to avoid races. */
	FNE_INTERNAL_RECONNECT,

	/* LSP walk finished. */
	FNE_LSP_FINISHED,
	/* Next hop groups walk finished. */
	FNE_NHG_FINISHED,
	/* RIB walk finished. */
	FNE_RIB_FINISHED,
	/* RMAC walk finished. */
	FNE_RMAC_FINISHED,
};

#define FPM_RECONNECT(fnc)                                                     \
	event_add_event((fnc)->fthread->master, fpm_process_event, (fnc),     \
			 FNE_INTERNAL_RECONNECT, &(fnc)->t_event)

#define WALK_FINISH(fnc, ev)                                                   \
	event_add_event((fnc)->fthread->master, fpm_process_event, (fnc),     \
			 (ev), NULL)

/*
 * Prototypes.
 */
static void fpm_process_event(struct event *t);
static int fpm_nl_enqueue(struct fpm_nl_ctx *fnc, struct zebra_dplane_ctx *ctx);
static void fpm_lsp_send(struct event *t);
static void fpm_lsp_reset(struct event *t);
static void fpm_nhg_send(struct event *t);
static void fpm_nhg_reset(struct event *t);
static void fpm_rib_send(struct event *t);
static void fpm_rib_reset(struct event *t);
static void fpm_rmac_send(struct event *t);
static void fpm_rmac_reset(struct event *t);
static void fpm_write(struct event *t);
static struct interface *fpm_mac_bridge_port(int ifindex,
					     struct interface **br_if);

/*
 * CLI.
 */
#define FPM_STR "Forwarding Plane Manager configuration\n"
DEFUN(fpm_use_route_replace, fpm_use_route_replace_cmd,
      "fpm use-route-replace",
      FPM_STR
      "Use netlink route replace semantics\n")
{
	gfnc->use_route_replace = true;
	return CMD_SUCCESS;
}

DEFUN(no_fpm_use_route_replace, no_fpm_use_route_replace_cmd,
      "no fpm use-route-replace",
      NO_STR
      FPM_STR
      "Use netlink route replace semantics\n")
{
	gfnc->use_route_replace = false;
	return CMD_SUCCESS;
}

DEFUN(fpm_set_address, fpm_set_address_cmd,
      "fpm address <A.B.C.D|X:X::X:X> [port (1-65535)]",
      FPM_STR
      "FPM remote listening server address\n"
      "Remote IPv4 FPM server\n"
      "Remote IPv6 FPM server\n"
      "FPM remote listening server port\n"
      "Remote FPM server port\n")
{
	struct sockaddr_in *sin;
	struct sockaddr_in6 *sin6;
	uint16_t port = 0;
	uint8_t naddr[INET6_BUFSIZ];

	if (argc == 5)
		port = strtol(argv[4]->arg, NULL, 10);

	/* Handle IPv4 addresses. */
	if (inet_pton(AF_INET, argv[2]->arg, naddr) == 1) {
		sin = (struct sockaddr_in *)&gfnc->addr;

		memset(sin, 0, sizeof(*sin));
		sin->sin_family = AF_INET;
		sin->sin_port =
			port ? htons(port) : htons(SOUTHBOUND_DEFAULT_PORT);
#ifdef HAVE_STRUCT_SOCKADDR_SA_LEN
		sin->sin_len = sizeof(*sin);
#endif /* HAVE_STRUCT_SOCKADDR_SA_LEN */
		memcpy(&sin->sin_addr, naddr, sizeof(sin->sin_addr));

		goto ask_reconnect;
	}

	/* Handle IPv6 addresses. */
	if (inet_pton(AF_INET6, argv[2]->arg, naddr) != 1) {
		vty_out(vty, "%% Invalid address: %s\n", argv[2]->arg);
		return CMD_WARNING;
	}

	sin6 = (struct sockaddr_in6 *)&gfnc->addr;
	memset(sin6, 0, sizeof(*sin6));
	sin6->sin6_family = AF_INET6;
	sin6->sin6_port = port ? htons(port) : htons(SOUTHBOUND_DEFAULT_PORT);
#ifdef HAVE_STRUCT_SOCKADDR_SA_LEN
	sin6->sin6_len = sizeof(*sin6);
#endif /* HAVE_STRUCT_SOCKADDR_SA_LEN */
	memcpy(&sin6->sin6_addr, naddr, sizeof(sin6->sin6_addr));

ask_reconnect:
	event_add_event(gfnc->fthread->master, fpm_process_event, gfnc,
			 FNE_RECONNECT, &gfnc->t_event);
	return CMD_SUCCESS;
}

DEFUN(no_fpm_set_address, no_fpm_set_address_cmd,
      "no fpm address [<A.B.C.D|X:X::X:X> [port <1-65535>]]",
      NO_STR
      FPM_STR
      "FPM remote listening server address\n"
      "Remote IPv4 FPM server\n"
      "Remote IPv6 FPM server\n"
      "FPM remote listening server port\n"
      "Remote FPM server port\n")
{
	event_add_event(gfnc->fthread->master, fpm_process_event, gfnc,
			 FNE_DISABLE, &gfnc->t_event);
	return CMD_SUCCESS;
}

DEFUN(fpm_use_nhg, fpm_use_nhg_cmd,
      "fpm use-next-hop-groups",
      FPM_STR
      "Use netlink next hop groups feature.\n")
{
	/* Already enabled. */
	if (gfnc->use_nhg)
		return CMD_SUCCESS;

	event_add_event(gfnc->fthread->master, fpm_process_event, gfnc,
			 FNE_TOGGLE_NHG, &gfnc->t_nhg);

	return CMD_SUCCESS;
}

DEFUN(no_fpm_use_nhg, no_fpm_use_nhg_cmd,
      "no fpm use-next-hop-groups",
      NO_STR
      FPM_STR
      "Use netlink next hop groups feature.\n")
{
	/* Already disabled. */
	if (!gfnc->use_nhg)
		return CMD_SUCCESS;

	event_add_event(gfnc->fthread->master, fpm_process_event, gfnc,
			 FNE_TOGGLE_NHG, &gfnc->t_nhg);

	return CMD_SUCCESS;
}

DEFUN(fpm_reset_counters, fpm_reset_counters_cmd,
      "clear fpm counters",
      CLEAR_STR
      FPM_STR
      "FPM statistic counters\n")
{
	event_add_event(gfnc->fthread->master, fpm_process_event, gfnc,
			 FNE_RESET_COUNTERS, &gfnc->t_event);
	return CMD_SUCCESS;
}

DEFUN(fpm_show_status,
      fpm_show_status_cmd,
      "show fpm status [json]$json",
      SHOW_STR FPM_STR "FPM status\n" JSON_STR)
{
	struct json_object *j;
	bool connected;
	uint16_t port;
	struct sockaddr_in *sin;
	struct sockaddr_in6 *sin6;
	char buf[BUFSIZ];

	bool json = false;
	if (argc == 4 && !strcmp(argv[3]->arg, "json")) {
		json = true;
	}
	connected = gfnc->socket > 0 ? true : false;

	switch (gfnc->addr.ss_family) {
	case AF_INET:
		sin = (struct sockaddr_in *)&gfnc->addr;
		snprintfrr(buf, sizeof(buf), "%pI4", &sin->sin_addr);
		port = ntohs(sin->sin_port);
		break;
	case AF_INET6:
		sin6 = (struct sockaddr_in6 *)&gfnc->addr;
		snprintfrr(buf, sizeof(buf), "%pI6", &sin6->sin6_addr);
		port = ntohs(sin6->sin6_port);
		break;
	default:
		strlcpy(buf, "Unknown", sizeof(buf));
		port = FPM_DEFAULT_PORT;
		break;
	}

	if (json) {
		j = json_object_new_object();

		json_object_boolean_add(j, "connected", connected);
		json_object_boolean_add(j, "useNHG", gfnc->use_nhg);
		json_object_boolean_add(j, "useRouteReplace",
					gfnc->use_route_replace);
		json_object_boolean_add(j, "disabled", gfnc->disabled);
		json_object_string_add(j, "address", buf);
		json_object_int_add(j, "port", port);

		vty_json(vty, j);
	} else {
		struct ttable *table = ttable_new(&ttable_styles[TTSTYLE_BLANK]);
		char *out;

		ttable_rowseps(table, 0, BOTTOM, true, '-');
		ttable_add_row(table, "Address to connect to|%s", buf);
		ttable_add_row(table, "Port|%u", port);
		ttable_add_row(table, "Connected|%s", connected ? "Yes" : "No");
		ttable_add_row(table, "Use Nexthop Groups|%s",
			       gfnc->use_nhg ? "Yes" : "No");
		ttable_add_row(table, "Use Route Replace Semantics|%s",
			       gfnc->use_route_replace ? "Yes" : "No");
		ttable_add_row(table, "Disabled|%s",
			       gfnc->disabled ? "Yes" : "No");

		out = ttable_dump(table, "\n");
		vty_out(vty, "%s\n", out);
		XFREE(MTYPE_TMP_TTABLE, out);

		ttable_del(table);
	}

	return CMD_SUCCESS;
}

DEFUN(fpm_show_counters, fpm_show_counters_cmd,
      "show fpm counters",
      SHOW_STR
      FPM_STR
      "FPM statistic counters\n")
{
	uint32_t curr_queue_len;

	frr_with_mutex (&gfnc->ctxqueue_mutex) {
		curr_queue_len = dplane_ctx_queue_count(&gfnc->ctxqueue);
	}

	vty_out(vty, "%30s\n%30s\n", "FPM counters", "============");

#define SHOW_COUNTER(label, counter) \
	vty_out(vty, "%28s: %u\n", (label), (counter))

	SHOW_COUNTER("Input bytes", gfnc->counters.bytes_read);
	SHOW_COUNTER("Output bytes", gfnc->counters.bytes_sent);
	SHOW_COUNTER("Output buffer current size", gfnc->counters.obuf_bytes);
	SHOW_COUNTER("Output buffer peak size", gfnc->counters.obuf_peak);
	SHOW_COUNTER("Connection closes", gfnc->counters.connection_closes);
	SHOW_COUNTER("Connection errors", gfnc->counters.connection_errors);
	SHOW_COUNTER("Data plane items processed",
		     gfnc->counters.dplane_contexts);
	SHOW_COUNTER("Data plane items enqueued", curr_queue_len);
	SHOW_COUNTER("Data plane items queue peak",
		     gfnc->counters.ctxqueue_len_peak);
	SHOW_COUNTER("Buffer full hits", gfnc->counters.buffer_full);
	SHOW_COUNTER("User FPM configurations", gfnc->counters.user_configures);
	SHOW_COUNTER("User FPM disable requests", gfnc->counters.user_disables);

#undef SHOW_COUNTER

	return CMD_SUCCESS;
}

DEFUN(fpm_show_counters_json, fpm_show_counters_json_cmd,
      "show fpm counters json",
      SHOW_STR
      FPM_STR
      "FPM statistic counters\n"
      JSON_STR)
{
	uint32_t curr_queue_len;

	frr_with_mutex (&gfnc->ctxqueue_mutex) {
		curr_queue_len = dplane_ctx_queue_count(&gfnc->ctxqueue);
	}

	struct json_object *jo;

	jo = json_object_new_object();
	json_object_int_add(jo, "bytes-read", gfnc->counters.bytes_read);
	json_object_int_add(jo, "bytes-sent", gfnc->counters.bytes_sent);
	json_object_int_add(jo, "obuf-bytes", gfnc->counters.obuf_bytes);
	json_object_int_add(jo, "obuf-bytes-peak", gfnc->counters.obuf_peak);
	json_object_int_add(jo, "connection-closes",
			    gfnc->counters.connection_closes);
	json_object_int_add(jo, "connection-errors",
			    gfnc->counters.connection_errors);
	json_object_int_add(jo, "data-plane-contexts",
			    gfnc->counters.dplane_contexts);
	json_object_int_add(jo, "data-plane-contexts-queue", curr_queue_len);
	json_object_int_add(jo, "data-plane-contexts-queue-peak",
			    gfnc->counters.ctxqueue_len_peak);
	json_object_int_add(jo, "buffer-full-hits", gfnc->counters.buffer_full);
	json_object_int_add(jo, "user-configures",
			    gfnc->counters.user_configures);
	json_object_int_add(jo, "user-disables", gfnc->counters.user_disables);
	vty_json(vty, jo);

	return CMD_SUCCESS;
}

static int fpm_write_config(struct vty *vty)
{
	struct sockaddr_in *sin;
	struct sockaddr_in6 *sin6;
	int written = 0;

	if (gfnc->disabled)
		return written;

	switch (gfnc->addr.ss_family) {
	case AF_INET:
		written = 1;
		sin = (struct sockaddr_in *)&gfnc->addr;
		vty_out(vty, "fpm address %pI4", &sin->sin_addr);
		if (sin->sin_port != htons(SOUTHBOUND_DEFAULT_PORT))
			vty_out(vty, " port %d", ntohs(sin->sin_port));

		vty_out(vty, "\n");
		break;
	case AF_INET6:
		written = 1;
		sin6 = (struct sockaddr_in6 *)&gfnc->addr;
		vty_out(vty, "fpm address %pI6", &sin6->sin6_addr);
		if (sin6->sin6_port != htons(SOUTHBOUND_DEFAULT_PORT))
			vty_out(vty, " port %d", ntohs(sin6->sin6_port));

		vty_out(vty, "\n");
		break;

	default:
		break;
	}

	if (!gfnc->use_nhg) {
		vty_out(vty, "no fpm use-next-hop-groups\n");
		written = 1;
	}

	if (!gfnc->use_route_replace) {
		vty_out(vty, "no fpm use-route-replace\n");
		written = 1;
	}

	return written;
}

static struct cmd_node fpm_node = {
	.name = "fpm",
	.node = FPM_NODE,
	.prompt = "",
	.config_write = fpm_write_config,
};

/*
 * FPM functions.
 */
static void fpm_connect(struct event *t);

static void fpm_reconnect(struct fpm_nl_ctx *fnc)
{
	bool cleaning_p = false;

	/* This is being called in the FPM pthread: ensure we don't deadlock
	 * with similar code that may be run in the main pthread.
	 */
	if (!atomic_compare_exchange_strong_explicit(
		    &fpm_cleaning_up, &cleaning_p, true, memory_order_seq_cst,
		    memory_order_seq_cst))
		return;

	/* Cancel all zebra threads first. */
	event_cancel_async(zrouter.master, &fnc->t_lspreset, NULL);
	event_cancel_async(zrouter.master, &fnc->t_lspwalk, NULL);
	event_cancel_async(zrouter.master, &fnc->t_nhgreset, NULL);
	event_cancel_async(zrouter.master, &fnc->t_nhgwalk, NULL);
	event_cancel_async(zrouter.master, &fnc->t_ribreset, NULL);
	event_cancel_async(zrouter.master, &fnc->t_ribwalk, NULL);
	event_cancel_async(zrouter.master, &fnc->t_rmacreset, NULL);
	event_cancel_async(zrouter.master, &fnc->t_rmacwalk, NULL);
	event_cancel_async(zrouter.master, &fnc->t_pinwalk, NULL);
	event_cancel_async(zrouter.master, &fnc->t_brportwalk, NULL);
	event_cancel_async(zrouter.master, &fnc->t_remmacwalk, NULL);

	/*
	 * Grab the lock to empty the streams (data plane might try to
	 * enqueue updates while we are closing).
	 */
	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	/* Avoid calling close on `-1`. */
	if (fnc->socket != -1) {
		close(fnc->socket);
		fnc->socket = -1;
	}

	stream_reset(fnc->ibuf);
	stream_reset(fnc->obuf);
	fnc->pin_session++;
	fnc->obuf_session++;
	event_cancel(&fnc->t_read);
	event_cancel(&fnc->t_write);

	/* Reset the barrier value */
	cleaning_p = true;
	atomic_compare_exchange_strong_explicit(
		&fpm_cleaning_up, &cleaning_p, false, memory_order_seq_cst,
		memory_order_seq_cst);

	/* FPM is disabled, don't attempt to connect. */
	if (fnc->disabled)
		return;

	event_add_timer(fnc->fthread->master, fpm_connect, fnc, 3,
			 &fnc->t_connect);
}

/*
 * MAC sync with SONiC.
 *
 * A local MAC has up to two owners: the hardware, which learnt it and which
 * fpmsyncd reports, and BGP, when an Ethernet Segment peer advertises it on a
 * local ES. The kernel bridge FDB holds the MAC while either owner has it:
 * this module writes the entry for the hardware, zebra writes it for BGP.
 * From FRR to SONiC go the remote MACs and the MAC pins below.
 */

/* A MAC event the FPM or dataplane thread passes to zebra's main thread. */
DEFINE_MTYPE_STATIC(ZEBRA, FPM_MAC_EVENT, "FPM MAC event");
/* An entry of the hardware MAC table below. */
DEFINE_MTYPE_STATIC(ZEBRA, FPM_HW_MAC, "FPM hardware MAC");
/* An entry of the pin table below. */
DEFINE_MTYPE_STATIC(ZEBRA, FPM_MAC_PIN, "FPM MAC pin");

/*
 * The MACs the hardware has, by VLAN and MAC, as fpmsyncd last reported them.
 * fpmsyncd reports a MAC only when it changes, but zebra can remove or
 * deactivate a local MAC the hardware still has: a flush, an Ethernet Segment
 * peer withdrawing its route, rereading the MACs of an L2VNI. This table is
 * how the module gives those back, and the static MACs of a port that was
 * down, once it comes up. Main thread only.
 */
PREDECL_HASH(fpm_hw_macs);

struct fpm_hw_mac_entry {
	struct fpm_hw_macs_item item;
	struct fpm_hw_mac hm;
	bool held;	/* not given to zebra, as its port was down */
};

static int fpm_hw_mac_cmp(const struct fpm_hw_mac_entry *a,
			  const struct fpm_hw_mac_entry *b)
{
	if (a->hm.vid != b->hm.vid)
		return a->hm.vid < b->hm.vid ? -1 : 1;

	return memcmp(a->hm.mac, b->hm.mac, ETH_ALEN);
}

static uint32_t fpm_hw_mac_hash(const struct fpm_hw_mac_entry *e)
{
	return jhash(e->hm.mac, ETH_ALEN, e->hm.vid);
}

DECLARE_HASH(fpm_hw_macs, struct fpm_hw_mac_entry, item, fpm_hw_mac_cmp,
	     fpm_hw_mac_hash);

static struct fpm_hw_macs_head hw_macs = INIT_HASH(hw_macs);

static struct fpm_hw_mac_entry *fpm_hw_mac_lookup(uint16_t vid,
						  const uint8_t *mac)
{
	struct fpm_hw_mac_entry key = {};

	key.hm.vid = vid;
	memcpy(key.hm.mac, mac, ETH_ALEN);

	return fpm_hw_macs_find(&hw_macs, &key);
}

/* Adds the MAC, or refreshes the port and stickiness of one already there. */
static struct fpm_hw_mac_entry *fpm_hw_mac_add(const struct fpm_hw_mac *hm)
{
	struct fpm_hw_mac_entry *e = fpm_hw_mac_lookup(hm->vid, hm->mac);

	if (e) {
		e->hm = *hm;
		return e;
	}

	e = XCALLOC(MTYPE_FPM_HW_MAC, sizeof(*e));
	e->hm = *hm;
	fpm_hw_macs_add(&hw_macs, e);
	return e;
}

static void fpm_hw_mac_del(uint16_t vid, const uint8_t *mac)
{
	struct fpm_hw_mac_entry *e = fpm_hw_mac_lookup(vid, mac);

	if (!e)
		return;

	fpm_hw_macs_del(&hw_macs, e);
	XFREE(MTYPE_FPM_HW_MAC, e);
}

/*
 * Pins: the static MACs zebra writes on the local port of an Ethernet Segment
 * for a host the segment peer synced, on a VLAN with or without an L2VNI.
 * Nothing else carries them to the ASIC. A pin zebra removed stays here,
 * unpinned, until its delete has left the output buffer. A pin with a write
 * left, or a removed one waiting for that, is also on one of the two work
 * lists below, which are all fpm_pin_flush() visits. Main thread only.
 */
PREDECL_HASH(fpm_mac_pins);
PREDECL_DLIST(fpm_pin_work);

struct fpm_pin {
	struct fpm_mac_pins_item item;
	struct fpm_pin_work_item work_item;
	struct fpm_pin_work_head *work;	/* the work list it is on, or NULL */
	struct fpm_mac_pin pin;
	bool unpinned;	/* zebra removed it; only its delete is left to write */
	uint32_t session; /* fnc->pin_session of the last write */
};

static int fpm_pin_cmp(const struct fpm_pin *a, const struct fpm_pin *b)
{
	if (a->pin.vid != b->pin.vid)
		return a->pin.vid < b->pin.vid ? -1 : 1;

	return memcmp(a->pin.mac, b->pin.mac, ETH_ALEN);
}

static uint32_t fpm_pin_hash(const struct fpm_pin *p)
{
	return jhash(p->pin.mac, ETH_ALEN, p->pin.vid);
}

DECLARE_HASH(fpm_mac_pins, struct fpm_pin, item, fpm_pin_cmp, fpm_pin_hash);
DECLARE_DLIST(fpm_pin_work, struct fpm_pin, work_item);

static struct fpm_mac_pins_head mac_pins = INIT_HASH(mac_pins);

/* Pins to write in this session, the add or the delete as each stands. */
static struct fpm_pin_work_head pins_unwritten = INIT_DLIST(pins_unwritten);
/* Removed pins whose delete is in the output buffer. */
static struct fpm_pin_work_head pins_draining = INIT_DLIST(pins_draining);

/* The number of pins, for the FPM thread, which may not look at them. */
static _Atomic uint32_t mac_pin_count;

/* Puts the pin on a work list, or with NULL on neither. */
static void fpm_pin_work_move(struct fpm_pin *p, struct fpm_pin_work_head *work)
{
	if (p->work == work)
		return;

	if (p->work)
		fpm_pin_work_del(p->work, p);
	if (work)
		fpm_pin_work_add_tail(work, p);
	p->work = work;
}

static struct fpm_pin *fpm_pin_find(uint16_t vid, const uint8_t *mac)
{
	struct fpm_pin key = {};

	key.pin.vid = vid;
	memcpy(key.pin.mac, mac, ETH_ALEN);

	return fpm_mac_pins_find(&mac_pins, &key);
}

static void fpm_pin_forget(struct fpm_pin *p)
{
	fpm_pin_work_move(p, NULL);
	fpm_mac_pins_del(&mac_pins, p);
	XFREE(MTYPE_FPM_MAC_PIN, p);
	atomic_fetch_sub_explicit(&mac_pin_count, 1, memory_order_relaxed);
}

/* False when the pin did not go into the output buffer: no room for it, or no
 * session. Otherwise *session is the session it went out in.
 */
static bool fpm_pin_write(struct fpm_nl_ctx *fnc, const struct fpm_mac_pin *pin,
			  bool del, uint32_t *session)
{
	uint64_t obytes, obytes_peak;
	uint8_t buf[128];
	size_t nl_len;

	nl_len = fpm_mac_pin_encode(pin, del, buf, sizeof(buf));

	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	/* fpm_reconnect() closes the socket under this lock, so the caller's
	 * check may be stale; the next connect replays the pins.
	 */
	if (fnc->socket == -1 || fnc->connecting)
		return false;

	*session = fnc->pin_session;
	if (nl_len == 0)
		return true;

	/* fpm_process_queue() takes a context once DPLANE_FPM_NL_BUF_SIZE bytes
	 * are free, and drops it if they are not when fpm_nl_enqueue() writes it,
	 * as the lock is not held in between: leave it that room.
	 */
	if (STREAM_WRITEABLE(fnc->obuf) <
	    DPLANE_FPM_NL_BUF_SIZE + nl_len + FPM_HEADER_SIZE) {
		atomic_fetch_add_explicit(&fnc->counters.buffer_full, 1,
					  memory_order_relaxed);
		return false;
	}

	stream_putc(fnc->obuf, 1);
	stream_putc(fnc->obuf, 1);
	stream_putw(fnc->obuf, (uint16_t)(nl_len + FPM_HEADER_SIZE));
	stream_write(fnc->obuf, buf, nl_len);

	/* As fpm_nl_enqueue() does: fpm_write() subtracts every byte it sends. */
	atomic_fetch_add_explicit(&fnc->counters.obuf_bytes,
				  nl_len + FPM_HEADER_SIZE, memory_order_relaxed);
	obytes = atomic_load_explicit(&fnc->counters.obuf_bytes,
				      memory_order_relaxed);
	obytes_peak = atomic_load_explicit(&fnc->counters.obuf_peak,
					   memory_order_relaxed);
	if (obytes_peak < obytes)
		atomic_store_explicit(&fnc->counters.obuf_peak, obytes,
				      memory_order_relaxed);

	/* Nothing else may follow it, so flush it here. */
	event_add_write(fnc->fthread->master, fpm_write, fnc, fnc->socket,
			&fnc->t_write);
	return true;
}

static void fpm_pin_flush(struct fpm_nl_ctx *fnc);
static bool fpm_pin_superseded(const struct fpm_pin *p);

static void fpm_pin_retry(struct event *t)
{
	fpm_pin_flush(EVENT_ARG(t));
}

/* True when the session has written all it queued to the socket. */
static bool fpm_pin_obuf_drained(struct fpm_nl_ctx *fnc, uint32_t *session)
{
	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	*session = fnc->pin_session;
	return STREAM_READABLE(fnc->obuf) == 0;
}

/*
 * Writes the pins on pins_unwritten, adds and deletes, but nothing for a MAC
 * zebra now sends as remote: that write replaces the pin in SONiC. A removed
 * pin then waits on pins_draining until its delete has left the output buffer
 * in the session that wrote it, and is forgotten; fpm_reconnect() drops the
 * buffer, and fpm_pin_replay() writes the delete again. When the buffer is
 * full, or a delete is still in it, it tries again a second later. Without a
 * session it leaves them to fpm_pin_replay().
 */
static void fpm_pin_flush(struct fpm_nl_ctx *fnc)
{
	struct fpm_pin *p;
	uint32_t session;

	if (fnc == NULL || fnc->socket == -1 || fnc->connecting)
		return;

	while ((p = fpm_pin_work_first(&pins_unwritten))) {
		if (fpm_pin_superseded(p)) {
			fpm_pin_forget(p);
			continue;
		}

		if (!fpm_pin_write(fnc, &p->pin, p->unpinned, &p->session)) {
			event_add_timer(zrouter.master, fpm_pin_retry, fnc, 1,
					&fnc->t_pinwalk);
			return;
		}
		fpm_pin_work_move(p, p->unpinned ? &pins_draining : NULL);
	}

	if (fpm_pin_work_count(&pins_draining) == 0)
		return;

	if (fpm_pin_obuf_drained(fnc, &session)) {
		frr_each_safe (fpm_pin_work, &pins_draining, p)
			if (p->session == session)
				fpm_pin_forget(p);
	}

	if (fpm_pin_work_count(&pins_draining))
		event_add_timer(zrouter.master, fpm_pin_retry, fnc, 1,
				&fnc->t_pinwalk);
}

/*
 * Every FPM connect writes the pins again, after the router MACs: SONiC may
 * have none of them, or still hold one zebra removed while the session was
 * down, or whose delete the reconnect dropped. Writing one twice is harmless.
 */
static void fpm_pin_replay(struct event *t)
{
	struct fpm_pin *p;

	frr_each (fpm_mac_pins, &mac_pins, p)
		fpm_pin_work_move(p, &pins_unwritten);

	fpm_pin_flush(EVENT_ARG(t));
}

static void fpm_pin_unpin(struct fpm_pin *p)
{
	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug("%s: unpinning %pEA vlan %u", __func__,
			   (const struct ethaddr *)p->pin.mac, p->pin.vid);
	p->unpinned = true;
	fpm_pin_work_move(p, &pins_unwritten);
	fpm_pin_flush(gfnc);
}

static struct zebra_mac *fpm_zebra_mac_lookup(struct interface *ifp,
					      struct interface *br_if,
					      vlanid_t vid,
					      const struct ethaddr *mac)
{
	struct zebra_evpn *zevpn = zebra_evpn_map_vlan(ifp, br_if, vid);

	return zevpn ? zebra_evpn_mac_lookup(zevpn, mac) : NULL;
}

/* BGP owns the local MAC: an Ethernet Segment peer advertises it. */
static bool fpm_mac_bgp_owned(struct zebra_mac *zmac)
{
	return zmac && CHECK_FLAG(zmac->flags, ZEBRA_MAC_LOCAL) &&
	       zebra_evpn_mac_is_static(zmac);
}

/* zebra's MAC for a pin, if any. Quiet when the pin's port has gone. */
static struct zebra_mac *fpm_pin_zebra_mac(const struct fpm_pin *p)
{
	struct interface *ifp;
	struct zebra_if *zif;
	struct ethaddr mac;

	ifp = if_lookup_by_index_per_nsid(NS_DEFAULT, p->pin.ifindex);
	zif = ifp ? ifp->info : NULL;
	if (!zif || !zif->brslave_info.br_if)
		return NULL;

	memcpy(mac.octet, p->pin.mac, ETH_ALEN);
	return fpm_zebra_mac_lookup(ifp, zif->brslave_info.br_if, p->pin.vid,
				    &mac);
}

/*
 * zebra sends the MAC to SONiC as remote: a remote MAC, or a static local one
 * it installs over the network port while the Ethernet Segment is down
 * (zebra_evpn_sync_mac_dp_install()), which needs an active ES nexthop group.
 */
static bool fpm_mac_sent_remote(struct zebra_mac *zmac)
{
	if (!zmac)
		return false;

	if (CHECK_FLAG(zmac->flags, ZEBRA_MAC_REMOTE))
		return true;

	return CHECK_FLAG(zmac->flags, ZEBRA_MAC_LOCAL) && zmac->es &&
	       zebra_evpn_es_local_mac_via_network_port(zmac->es) &&
	       zebra_evpn_mac_is_static(zmac) &&
	       CHECK_FLAG(zmac->es->flags, ZEBRA_EVPNES_NHG_ACTIVE);
}

/* The remote write zebra makes for the MAC stands for the pin in SONiC. */
static bool fpm_pin_superseded(const struct fpm_pin *p)
{
	return fpm_mac_sent_remote(fpm_pin_zebra_mac(p));
}

/*
 * The hardware no longer has the MAC. If BGP still owns it, the MAC goes from
 * hardware and BGP to BGP only: zebra keeps it local-inactive and keeps its
 * kernel entry. Otherwise no owner is left and the kernel entry is removed, or
 * on a VLAN with no L2VNI gives way to the pin it was written over. On an L2VNI
 * zebra holds the MAC, pin included, so no pin is put back.
 */
static void fpm_hw_mac_lost(struct interface *ifp, struct interface *br_if,
			    vlanid_t vid, struct ethaddr *mac)
{
	struct interface *pin_br_if = NULL;
	struct interface *pin_ifp = NULL;
	struct zebra_evpn *zevpn;
	struct fpm_pin *p = NULL;

	zebra_vxlan_local_mac_del(ifp, br_if, mac, vid);

	zevpn = zebra_evpn_map_vlan(ifp, br_if, vid);
	if (zevpn && fpm_mac_bgp_owned(zebra_evpn_mac_lookup(zevpn, mac)))
		return;

	if (!zevpn)
		p = fpm_pin_find(vid, mac->octet);
	if (p && !p->unpinned)
		pin_ifp = fpm_mac_bridge_port(p->pin.ifindex, &pin_br_if);
	if (pin_ifp) {
		dplane_local_mac_add(pin_ifp, pin_br_if, vid, mac, false, true,
				     false);
		return;
	}

	dplane_local_mac_del(ifp, br_if, vid, mac);
}

static struct interface *fpm_mac_bridge_port(int ifindex,
					     struct interface **br_if)
{
	struct interface *ifp;
	struct zebra_if *zif;

	/* By ifindex in the namespace, like zebra's kernel FDB path: a bridge port
	 * is not tied to a VRF. Only bridge ports carry MACs.
	 */
	ifp = if_lookup_by_index_per_nsid(NS_DEFAULT, ifindex);
	if (!ifp) {
		zlog_warn("%s: unknown ifindex %d", __func__, ifindex);
		return NULL;
	}

	zif = ifp->info;
	if (!zif || !zif->brslave_info.br_if) {
		zlog_warn("%s: %s is not a bridge slave", __func__, ifp->name);
		return NULL;
	}

	*br_if = zif->brslave_info.br_if;
	return ifp;
}

/*
 * The hardware has the MAC. Write it to the kernel bridge FDB as externally
 * learnt, which the kernel needs to complete ARP/ND to the host, then give it
 * to zebra as a local MAC. In mac-ext-learn mode zebra writes only
 * local-inactive entries, so the active one is written here, also after a move
 * between ports. It is queued ahead of any write zebra makes for the MAC, so
 * zebra's lands last.
 *
 * Not while the port is down: zebra skips such kernel learns in mac-ext-learn
 * mode, and in fpm mode the learns come from here, be it one fpmsyncd reported
 * before the port went down or a MAC given back from the table above. SONiC
 * flushes the port's dynamic MACs as it goes down, and the hardware learns them
 * again once it is up. It keeps the static ones, which fpmsyncd reports only
 * once, so fpm_hw_macs_port_up() gives those to zebra when the port comes up.
 */
static void fpm_hw_mac_learnt(struct interface *ifp, struct interface *br_if,
			      struct fpm_hw_mac_entry *e)
{
	struct ethaddr mac;

	memcpy(mac.octet, e->hm.mac, ETH_ALEN);

	e->held = !if_is_operative(ifp);
	if (e->held) {
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: %s is down, not learning %pEA vlan %u",
				   __func__, ifp->name, &mac, e->hm.vid);
		return;
	}

	dplane_local_mac_add(ifp, br_if, e->hm.vid, &mac, e->hm.sticky, 0, 0);

	zebra_vxlan_local_mac_add_update(ifp, br_if, &mac, e->hm.vid,
					 e->hm.sticky, false, false);
}

/*
 * SONiC to FRR: a MAC the hardware learnt or lost. Runs on zebra's main
 * thread, which owns the interface and EVPN tables.
 */
static void fpm_apply_hw_mac(struct event *t)
{
	struct fpm_hw_mac *hm = EVENT_ARG(t);
	struct interface *br_if = NULL;
	struct interface *ifp;
	struct ethaddr mac;

	ifp = fpm_mac_bridge_port(hm->ifindex, &br_if);
	if (!ifp || hm->del) {
		/* Out of the table first: the kernel entry removal below comes
		 * back through fpm_kernel_mac_write(), which would otherwise give
		 * the MAC straight back to zebra.
		 */
		fpm_hw_mac_del(hm->vid, hm->mac);
		if (ifp) {
			memcpy(mac.octet, hm->mac, ETH_ALEN);
			fpm_hw_mac_lost(ifp, br_if, hm->vid, &mac);
		}
		goto done;
	}

	fpm_hw_mac_learnt(ifp, br_if, fpm_hw_mac_add(hm));

done:
	XFREE(MTYPE_FPM_MAC_EVENT, hm);
}

/*
 * zebra wrote or removed a local MAC. A static write is a pin. This module
 * never removes a pinned entry itself, fpm_hw_mac_lost() restores it instead,
 * so a removal on the pinned port is zebra's. On a VLAN with an L2VNI zebra
 * also ends a pin with a plain write, once the segment peer no longer has the
 * MAC; the plain write fpm_hw_mac_learnt() makes leaves zebra's MAC static.
 */
static void fpm_pin_recheck(const struct fpm_hw_mac *written)
{
	struct interface *br_if = NULL;
	struct zebra_evpn *zevpn;
	struct interface *ifp;
	struct ethaddr mac;
	struct fpm_pin *p;
	bool pinned;

	p = fpm_pin_find(written->vid, written->mac);
	pinned = p && !p->unpinned;

	if (written->del) {
		if (pinned && p->pin.ifindex == written->ifindex)
			fpm_pin_unpin(p);
		return;
	}

	if (!written->set_static) {
		if (!pinned)
			return;

		ifp = fpm_mac_bridge_port(written->ifindex, &br_if);
		zevpn = ifp ? zebra_evpn_map_vlan(ifp, br_if, written->vid)
			    : NULL;
		memcpy(mac.octet, written->mac, ETH_ALEN);
		if (zevpn &&
		    !fpm_mac_bgp_owned(zebra_evpn_mac_lookup(zevpn, &mac)))
			fpm_pin_unpin(p);
		return;
	}

	/* Already pinned there, as when fpm_hw_mac_lost() restored it. */
	if (pinned && p->pin.ifindex == written->ifindex)
		return;

	ifp = fpm_mac_bridge_port(written->ifindex, &br_if);
	if (!ifp)
		return;

	if (!p) {
		p = XCALLOC(MTYPE_FPM_MAC_PIN, sizeof(*p));
		p->pin.vid = written->vid;
		memcpy(p->pin.mac, written->mac, ETH_ALEN);
		fpm_mac_pins_add(&mac_pins, p);
		atomic_fetch_add_explicit(&mac_pin_count, 1,
					  memory_order_relaxed);
	}
	p->pin.ifindex = written->ifindex;
	p->unpinned = false;
	fpm_pin_work_move(p, &pins_unwritten);

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug("%s: pinning %pEA vlan %u on %s", __func__,
			   (const struct ethaddr *)written->mac, written->vid,
			   ifp->name);
	fpm_pin_flush(gfnc);
}

/*
 * zebra removed the kernel entry of a local MAC, to flush it or because an
 * Ethernet Segment peer withdrew its route, or wrote it for a MAC it holds
 * local-inactive. If the hardware still has the MAC it still owns it, and
 * fpmsyncd will not report it again, so give it back to zebra.
 */
static void fpm_hw_mac_recheck(struct event *t)
{
	struct fpm_hw_mac *written = EVENT_ARG(t);
	struct interface *br_if = NULL;
	struct fpm_hw_mac_entry *e;
	struct interface *ifp;
	struct zebra_mac *zmac;
	struct ethaddr mac;

	fpm_pin_recheck(written);

	e = fpm_hw_mac_lookup(written->vid, written->mac);
	if (!e)
		goto done;

	ifp = fpm_mac_bridge_port(e->hm.ifindex, &br_if);
	if (!ifp)
		goto done;

	/* zebra holds the MAC as remote. If the host moved, fpmsyncd reports it
	 * gone; if not, the hardware learns it again on its next frame.
	 */
	memcpy(mac.octet, e->hm.mac, ETH_ALEN);
	zmac = fpm_zebra_mac_lookup(ifp, br_if, e->hm.vid, &mac);
	if (zmac && CHECK_FLAG(zmac->flags, ZEBRA_MAC_REMOTE))
		goto done;

	/* An entry written for an active MAC agrees with the hardware. */
	if (!written->del &&
	    !(zmac && CHECK_FLAG(zmac->flags, ZEBRA_MAC_LOCAL_INACTIVE)))
		goto done;

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug("%s: giving %pEA vlan %u on %s back to zebra",
			   __func__, &mac, e->hm.vid, ifp->name);
	fpm_hw_mac_learnt(ifp, br_if, e);

done:
	XFREE(MTYPE_FPM_MAC_EVENT, written);
}

/*
 * FRR to SONiC: a remote write for a MAC went into the output buffer. In SONiC
 * it replaces or removes the MAC's row, pin included. While zebra sends the MAC
 * as remote the pin is forgotten. Otherwise zebra took the MAC back while the
 * write was queued, and the pin, or its delete, goes out again after it.
 */
static void fpm_pin_remote_written(struct event *t)
{
	struct fpm_hw_mac *rm = EVENT_ARG(t);
	struct zebra_mac *zmac;
	struct fpm_pin *p;

	p = fpm_pin_find(rm->vid, rm->mac);
	if (!p)
		goto done;

	zmac = fpm_pin_zebra_mac(p);
	if (fpm_mac_sent_remote(zmac)) {
		fpm_pin_forget(p);
		goto done;
	}

	if (!fpm_mac_bgp_owned(zmac))
		p->unpinned = true;
	fpm_pin_work_move(p, &pins_unwritten);
	fpm_pin_flush(gfnc);

done:
	XFREE(MTYPE_FPM_MAC_EVENT, rm);
}

/* A remote write for the MAC was just queued, on the FPM or main thread. */
static void fpm_pin_remote_queued(const struct zebra_dplane_ctx *ctx)
{
	struct fpm_hw_mac *rm;

	if (!atomic_load_explicit(&mac_pin_count, memory_order_relaxed))
		return;

	rm = XCALLOC(MTYPE_FPM_MAC_EVENT, sizeof(*rm));
	rm->vid = dplane_ctx_mac_get_vlan(ctx);
	memcpy(rm->mac, dplane_ctx_mac_get_addr(ctx)->octet, ETH_ALEN);

	event_add_event(zrouter.master, fpm_pin_remote_written, rm, 0, NULL);
}

static struct event *t_hw_macs_give_back;

/*
 * zebra reread the local MACs of an L2VNI, or of all of them, which it takes
 * from this module rather than the kernel. Give it those the hardware has that
 * it lacks or holds inactive.
 */
static void fpm_hw_macs_give_back(struct event *t)
{
	struct interface *br_if = NULL;
	struct fpm_hw_mac_entry *e;
	unsigned int given = 0;
	struct zebra_evpn *zevpn;
	struct interface *ifp;
	struct zebra_mac *zmac;
	struct ethaddr mac;

	frr_each (fpm_hw_macs, &hw_macs, e) {
		ifp = fpm_mac_bridge_port(e->hm.ifindex, &br_if);
		if (!ifp)
			continue;

		zevpn = zebra_evpn_map_vlan(ifp, br_if, e->hm.vid);
		if (!zevpn)
			continue;

		/* As in fpm_hw_mac_recheck(): zebra holds the MAC as remote, or
		 * as an active local MAC, which agrees with the hardware.
		 */
		memcpy(mac.octet, e->hm.mac, ETH_ALEN);
		zmac = zebra_evpn_mac_lookup(zevpn, &mac);
		if (zmac && (CHECK_FLAG(zmac->flags, ZEBRA_MAC_REMOTE) ||
			     (CHECK_FLAG(zmac->flags, ZEBRA_MAC_LOCAL) &&
			      !CHECK_FLAG(zmac->flags,
					  ZEBRA_MAC_LOCAL_INACTIVE))))
			continue;

		fpm_hw_mac_learnt(ifp, br_if, e);
		if (!e->held)
			given++;
	}

	if (given)
		zlog_info("%s: gave zebra %u MAC(s) the hardware has", __func__,
			  given);
}

/*
 * A bridge port came up. Give zebra the static MACs fpmsyncd reported on it
 * while it was down, which fpm_hw_mac_learnt() held back. The dynamic ones stay
 * held: SONiC flushed them as the port went down, so fpmsyncd reports them
 * gone, and the hardware learns them again.
 */
static void fpm_hw_macs_port_up(struct event *t)
{
	struct interface *br_if = NULL;
	struct fpm_hw_mac_entry *e;
	unsigned int given = 0;
	struct interface *ifp;

	ifp = fpm_mac_bridge_port(EVENT_VAL(t), &br_if);
	if (!ifp || !if_is_operative(ifp))
		return;

	frr_each (fpm_hw_macs, &hw_macs, e) {
		if (!e->held || !e->hm.sticky || e->hm.ifindex != ifp->ifindex)
			continue;

		fpm_hw_mac_learnt(ifp, br_if, e);
		given++;
	}

	if (given)
		zlog_info("%s: %s is up, gave zebra %u static MAC(s) held while it was down",
			  __func__, ifp->name, given);
}

/* Called from zebra's if_up(), applied once it is done. if_up() also runs for
 * a port that stays up, when its flags change; then nothing is held.
 */
static int fpm_dplane_mac_port_up(struct interface *ifp)
{
	event_add_event(zrouter.master, fpm_hw_macs_port_up, NULL, ifp->ifindex,
			NULL);
	return 0;
}

/*
 * A bridge port left its bridge or is going away. The kernel flushed its FDB
 * entries, static ones included, and none of zebra's writes for them reach
 * this module: zebra deletes nothing the flush removed, and the static entries
 * it writes again for synced MACs fail while the port is out of the bridge.
 * End the port's pins, so that SONiC removes their static entries too. A MAC
 * is pinned again when zebra next writes it static.
 */
static int fpm_dplane_mac_port_flush(struct interface *ifp)
{
	struct fpm_pin *p;
	uint32_t ended = 0;

	frr_each (fpm_mac_pins, &mac_pins, p) {
		if (p->unpinned || p->pin.ifindex != ifp->ifindex)
			continue;
		p->unpinned = true;
		fpm_pin_work_move(p, &pins_unwritten);
		ended++;
	}

	if (ended) {
		zlog_info("%s: the FDB of %s was flushed, ending %u MAC pin(s)",
			  __func__, ifp->name, ended);
		fpm_pin_flush(gfnc);
	}
	return 0;
}

/* Seed the L3MH cache from active hardware learns on the main thread. */
static int fpm_l3mh_mac_seed(void)
{
	struct fpm_hw_mac_entry *e;

	frr_each (fpm_hw_macs, &hw_macs, e) {
		struct interface *br_if = NULL;
		struct interface *ifp;
		struct ethaddr mac;

		/* A held dynamic learn is stale until the hardware reports it again. */
		if (e->held)
			continue;

		ifp = fpm_mac_bridge_port(e->hm.ifindex, &br_if);
		if (!ifp || !if_is_operative(ifp) || zebra_evpn_map_vlan(ifp, br_if, e->hm.vid))
			continue;

		memcpy(mac.octet, e->hm.mac, ETH_ALEN);
		zebra_evpn_l3vni_local_mac_update(ifp, br_if, &mac, e->hm.vid, true);
	}

	return 0;
}

/* Runs inside zebra's VNI processing, so the MACs follow once it is done. One
 * pass serves a burst of reads, such as one per L2VNI.
 */
static int fpm_dplane_mac_read(struct zebra_evpn *zevpn)
{
	event_add_event(zrouter.master, fpm_hw_macs_give_back, NULL, 0,
			&t_hw_macs_give_back);
	return 0;
}

/*
 * zebra wrote or removed the kernel entry of a local MAC. Seen on the dataplane
 * thread, checked on the main thread, which owns the hardware MAC table.
 */
static void fpm_kernel_mac_write(const struct zebra_dplane_ctx *ctx)
{
	struct fpm_hw_mac *written;

	written = XCALLOC(MTYPE_FPM_MAC_EVENT, sizeof(*written));
	written->ifindex = dplane_ctx_get_ifindex(ctx);
	written->vid = dplane_ctx_mac_get_vlan(ctx);
	memcpy(written->mac, dplane_ctx_mac_get_addr(ctx)->octet, ETH_ALEN);
	written->del = dplane_ctx_get_op(ctx) == DPLANE_OP_MAC_DELETE;
	written->set_static = CHECK_FLAG(dplane_ctx_mac_get_update_flags(ctx),
					 DPLANE_MAC_SET_STATIC);

	event_add_event(zrouter.master, fpm_hw_mac_recheck, written, 0, NULL);
}

/*
 * SONiC to FRR: fpmsyncd reports a MAC the hardware learnt or lost. Decoded
 * here on the FPM thread, applied by fpm_apply_hw_mac() on the main thread.
 */
static void fpm_read_hw_mac(struct nlmsghdr *hdr)
{
	struct fpm_hw_mac decoded;
	struct fpm_hw_mac *hm;

	if (!fpm_mac_decode(hdr, &decoded)) {
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: ignoring unusable MAC message", __func__);
		return;
	}

	hm = XCALLOC(MTYPE_FPM_MAC_EVENT, sizeof(*hm));
	*hm = decoded;

	event_add_event(zrouter.master, fpm_apply_hw_mac, hm, 0, NULL);
}

/* FRR to SONiC: a remote MAC, in the encoding fpm_mac_encode() documents. */
static ssize_t fpm_remote_mac_encode(const struct zebra_dplane_ctx *ctx,
				     uint8_t *buf, size_t buflen)
{
	const struct ipaddr *vtep = dplane_ctx_mac_get_vtep_ip(ctx);
	struct fpm_remote_mac rm = {};

	rm.ifindex = dplane_ctx_get_ifindex(ctx);
	memcpy(rm.mac, dplane_ctx_mac_get_addr(ctx)->octet, ETH_ALEN);
	rm.vid = dplane_ctx_mac_get_vlan(ctx);
	rm.vni = dplane_ctx_mac_get_vni(ctx);
	rm.nhg_id = dplane_ctx_mac_get_nhg_id(ctx);
	rm.del = dplane_ctx_get_op(ctx) == DPLANE_OP_MAC_DELETE;
	rm.sticky = dplane_ctx_mac_is_sticky(ctx);
	if (IS_IPADDR_V4(vtep)) {
		rm.vtep_family = AF_INET;
		memcpy(rm.vtep, &vtep->ipaddr_v4, sizeof(vtep->ipaddr_v4));
	} else if (IS_IPADDR_V6(vtep)) {
		rm.vtep_family = AF_INET6;
		memcpy(rm.vtep, &vtep->ipaddr_v6, sizeof(vtep->ipaddr_v6));
	}

	return (ssize_t)fpm_mac_encode(&rm, buf, buflen);
}

static void fpm_read(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	fpm_msg_hdr_t fpm;
	ssize_t rv;
	char buf[65535];
	struct nlmsghdr *hdr;
	struct zebra_dplane_ctx *ctx;
	size_t available_bytes;
	size_t hdr_available_bytes;
	int ival;
	struct dplane_ctx_list_head batch_list;

	/* Initialize the batch list */
	dplane_ctx_q_init(&batch_list);

	/* Let's ignore the input at the moment. */
	rv = stream_read_try(fnc->ibuf, fnc->socket,
			     STREAM_WRITEABLE(fnc->ibuf));
	if (rv == 0) {
		atomic_fetch_add_explicit(&fnc->counters.connection_closes, 1,
					  memory_order_relaxed);

		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: connection closed", __func__);

		FPM_RECONNECT(fnc);
		return;
	}
	if (rv == -1) {
		atomic_fetch_add_explicit(&fnc->counters.connection_errors, 1,
					  memory_order_relaxed);
		zlog_warn("%s: connection failure: %s", __func__,
			  strerror(errno));
		FPM_RECONNECT(fnc);
		return;
	}

	/* Schedule the next read */
	event_add_read(fnc->fthread->master, fpm_read, fnc, fnc->socket,
			&fnc->t_read);

	/* We've got an interruption. */
	if (rv == -2)
		return;


	/* Account all bytes read. */
	atomic_fetch_add_explicit(&fnc->counters.bytes_read, rv,
				  memory_order_relaxed);

	available_bytes = STREAM_READABLE(fnc->ibuf);
	while (available_bytes) {
		if (available_bytes < (ssize_t)FPM_MSG_HDR_LEN) {
			stream_pulldown(fnc->ibuf);
			goto send_batch;
		}

		fpm.version = stream_getc(fnc->ibuf);
		fpm.msg_type = stream_getc(fnc->ibuf);
		fpm.msg_len = stream_getw(fnc->ibuf);

		if (fpm.version != FPM_PROTO_VERSION &&
		    fpm.msg_type != FPM_MSG_TYPE_NETLINK) {
			stream_reset(fnc->ibuf);
			zlog_warn(
				"%s: Received version/msg_type %u/%u, expected 1/1",
				__func__, fpm.version, fpm.msg_type);

			FPM_RECONNECT(fnc);
			goto send_batch;
		}

		/*
		 * If the passed in length doesn't even fill in the header
		 * something is wrong and reset.
		 */
		if (fpm.msg_len < FPM_MSG_HDR_LEN) {
			zlog_warn(
				"%s: Received message length: %u that does not even fill the FPM header",
				__func__, fpm.msg_len);
			FPM_RECONNECT(fnc);
			goto send_batch;
		}

		/*
		 * If we have not received the whole payload, reset the stream
		 * back to the beginning of the header and move it to the
		 * top.
		 */
		if (fpm.msg_len > available_bytes) {
			stream_rewind_getp(fnc->ibuf, FPM_MSG_HDR_LEN);
			stream_pulldown(fnc->ibuf);
			goto send_batch;
		}

		available_bytes -= FPM_MSG_HDR_LEN;

		/*
		 * Place the data from the stream into a buffer
		 */
		hdr = (struct nlmsghdr *)buf;
		stream_get(buf, fnc->ibuf, fpm.msg_len - FPM_MSG_HDR_LEN);
		hdr_available_bytes = fpm.msg_len - FPM_MSG_HDR_LEN;
		available_bytes -= hdr_available_bytes;

		if (hdr->nlmsg_len > fpm.msg_len) {
			zlog_warn(
				"%s: Received a inner header length of %u that is greater than the fpm total length of %u",
				__func__, hdr->nlmsg_len, fpm.msg_len);
			FPM_RECONNECT(fnc);
		}
		/* Not enough bytes available. */
		if (hdr->nlmsg_len > hdr_available_bytes) {
			zlog_warn(
				"%s: [seq=%u] invalid message length %u (> %zu)",
				__func__, hdr->nlmsg_seq, hdr->nlmsg_len,
				available_bytes);
			continue;
		}

		if (!(hdr->nlmsg_flags & NLM_F_REQUEST)) {
			if (IS_ZEBRA_DEBUG_FPM)
				zlog_debug(
					"%s: [seq=%u] not a request, skipping",
					__func__, hdr->nlmsg_seq);

			/*
			 * This request is a bust, go to the next one
			 */
			continue;
		}

		switch (hdr->nlmsg_type) {
		case RTM_NEWROUTE:
			/* Sanity check: need at least route msg header size. */
			if (hdr->nlmsg_len < sizeof(struct rtmsg)) {
				zlog_warn("%s: [seq=%u] invalid message length %u (< %zu)",
					  __func__, hdr->nlmsg_seq,
					  hdr->nlmsg_len, sizeof(struct rtmsg));
				break;
			}

			/*
			 * Parse the route data into a dplane ctx, add to ctx list
 			 * and enqueue the batch of ctx to zebra for processing.
 			 */
			ctx = dplane_ctx_alloc();
			dplane_ctx_route_init(ctx, DPLANE_OP_ROUTE_NOTIFY, NULL,
 					      NULL);

			if (netlink_route_notify_read_ctx(hdr, 0, ctx) >= 0) {
				/* In the FPM encoding, the vrfid is present */
				ival = dplane_ctx_get_table(ctx);
				dplane_ctx_set_vrf(ctx, ival);
				dplane_ctx_set_table(ctx,
								ZEBRA_ROUTE_TABLE_UNKNOWN);

				/* Add to the list for batching */
				dplane_ctx_enqueue_tail(&batch_list, ctx);
			} else {
				/*
				 * Let's continue to read other messages
				 * Even if we ignore this one.
				 */
				dplane_ctx_fini(&ctx);
 				stream_pulldown(fnc->ibuf);
			}
			break;
		case RTM_NEWNEIGH:
		case RTM_DELNEIGH: {
			struct ndmsg *ndm;

			if (hdr->nlmsg_len < NLMSG_LENGTH(sizeof(struct ndmsg))) {
				zlog_warn("%s: [seq=%u] invalid neighbour message length %u",
					  __func__, hdr->nlmsg_seq,
					  hdr->nlmsg_len);
				break;
			}

			ndm = NLMSG_DATA(hdr);
			if (ndm->ndm_family != AF_BRIDGE) {
				if (IS_ZEBRA_DEBUG_FPM)
					zlog_debug("%s: ignoring non-bridge neighbour message",
						   __func__);
				break;
			}

			fpm_read_hw_mac(hdr);
			break;
		}
		default:
			if (IS_ZEBRA_DEBUG_FPM)
				zlog_debug(
					"%s: Received message type %u which is not currently handled",
					__func__, hdr->nlmsg_type);
			break;
		}
	}

	stream_reset(fnc->ibuf);

send_batch:
	/* Send all contexts to zebra in a single batch if we have any */
	if (dplane_ctx_queue_count(&batch_list) > 0) {
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: Sending batch of %u contexts to zebra", __func__,
				   dplane_ctx_queue_count(&batch_list));
		dplane_provider_enqueue_ctx_list_to_zebra(&batch_list);
	}
}

static void fpm_write(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	socklen_t statuslen;
	ssize_t bwritten;
	int rv, status;
	size_t btotal;

	if (fnc->connecting == true) {
		status = 0;
		statuslen = sizeof(status);

		rv = getsockopt(fnc->socket, SOL_SOCKET, SO_ERROR, &status,
				&statuslen);
		if (rv == -1 || status != 0) {
			if (rv != -1)
				zlog_warn("%s: connection failed: %s", __func__,
					  strerror(status));
			else
				zlog_warn("%s: SO_ERROR failed: %s", __func__,
					  strerror(status));

			atomic_fetch_add_explicit(
				&fnc->counters.connection_errors, 1,
				memory_order_relaxed);

			FPM_RECONNECT(fnc);
			return;
		}

		fnc->connecting = false;

		/*
		 * Starting with LSPs walk all FPM objects, marking them
		 * as unsent and then replaying them.
		 */
		event_add_timer(zrouter.master, fpm_lsp_reset, fnc, 0,
				 &fnc->t_lspreset);

		/* Permit receiving messages now. */
		event_add_read(fnc->fthread->master, fpm_read, fnc,
				fnc->socket, &fnc->t_read);
	}

	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	while (true) {
		/* Stream is empty: reset pointers and return. */
		if (STREAM_READABLE(fnc->obuf) == 0) {
			stream_reset(fnc->obuf);
			break;
		}

		/* Try to write all at once. */
		btotal = stream_get_endp(fnc->obuf) -
			stream_get_getp(fnc->obuf);
		bwritten = write(fnc->socket, stream_pnt(fnc->obuf), btotal);
		if (bwritten == 0) {
			atomic_fetch_add_explicit(
				&fnc->counters.connection_closes, 1,
				memory_order_relaxed);

			if (IS_ZEBRA_DEBUG_FPM)
				zlog_debug("%s: connection closed", __func__);
			break;
		}
		if (bwritten == -1) {
			/* Attempt to continue if blocked by a signal. */
			if (errno == EINTR)
				continue;
			/* Receiver is probably slow, lets give it some time. */
			if (errno == EAGAIN || errno == EWOULDBLOCK)
				break;

			atomic_fetch_add_explicit(
				&fnc->counters.connection_errors, 1,
				memory_order_relaxed);
			zlog_warn("%s: connection failure: %s", __func__,
				  strerror(errno));

			FPM_RECONNECT(fnc);
			return;
		}

		/* Account all bytes sent. */
		atomic_fetch_add_explicit(&fnc->counters.bytes_sent, bwritten,
					  memory_order_relaxed);

		/* Account number of bytes free. */
		atomic_fetch_sub_explicit(&fnc->counters.obuf_bytes, bwritten,
					  memory_order_relaxed);

		stream_forward_getp(fnc->obuf, (size_t)bwritten);
	}

	/* Stream is not empty yet, we must schedule more writes. */
	if (STREAM_READABLE(fnc->obuf)) {
		stream_pulldown(fnc->obuf);
		event_add_write(fnc->fthread->master, fpm_write, fnc,
				 fnc->socket, &fnc->t_write);
		return;
	}
}

static void fpm_connect(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	struct sockaddr_in *sin = (struct sockaddr_in *)&fnc->addr;
	struct sockaddr_in6 *sin6 = (struct sockaddr_in6 *)&fnc->addr;
	socklen_t slen;
	int rv, sock;
	char addrstr[INET6_ADDRSTRLEN];

	sock = socket(fnc->addr.ss_family, SOCK_STREAM, 0);
	if (sock == -1) {
		flog_err(EC_LIB_SOCKET, "%s: fpm socket failed: %s", __func__,
			 safe_strerror(errno));
		event_add_timer(fnc->fthread->master, fpm_connect, fnc, 3,
				 &fnc->t_connect);
		return;
	}

	set_nonblocking(sock);

	if (fnc->addr.ss_family == AF_INET) {
		inet_ntop(AF_INET, &sin->sin_addr, addrstr, sizeof(addrstr));
		slen = sizeof(*sin);
	} else {
		inet_ntop(AF_INET6, &sin6->sin6_addr, addrstr, sizeof(addrstr));
		slen = sizeof(*sin6);
	}

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug("%s: attempting to connect to %s:%d", __func__,
			   addrstr, ntohs(sin->sin_port));

	rv = connect(sock, (struct sockaddr *)&fnc->addr, slen);
	if (rv == -1 && errno != EINPROGRESS) {
		atomic_fetch_add_explicit(&fnc->counters.connection_errors, 1,
					  memory_order_relaxed);
		close(sock);
		zlog_warn("%s: fpm connection failed: %s", __func__,
			  strerror(errno));
		event_add_timer(fnc->fthread->master, fpm_connect, fnc, 3,
				 &fnc->t_connect);
		return;
	}

	fnc->connecting = (errno == EINPROGRESS);
	fnc->socket = sock;
	if (!fnc->connecting)
		event_add_read(fnc->fthread->master, fpm_read, fnc, sock,
				&fnc->t_read);
	event_add_write(fnc->fthread->master, fpm_write, fnc, sock,
			 &fnc->t_write);

	/*
	 * Starting with LSPs walk all FPM objects, marking them
	 * as unsent and then replaying them.
	 *
	 * If we are not connected, then delay the objects reset/send.
	 */
	if (!fnc->connecting)
		event_add_timer(zrouter.master, fpm_lsp_reset, fnc, 0,
				 &fnc->t_lspreset);
}

static struct zebra_vrf *vrf_lookup_by_table_id(uint32_t table_id)
{
 	struct vrf *vrf;
 	struct zebra_vrf *zvrf;

 	RB_FOREACH (vrf, vrf_id_head, &vrfs_by_id) {
 		zvrf = vrf->info;
 		if (zvrf == NULL)
 			continue;
 		/* case vrf with netns : match the netnsid */
 		if (vrf_is_backend_netns()) {
 			return NULL;
 		} else {
 			/* VRF is VRF_BACKEND_VRF_LITE */
 			if (zvrf->table_id != table_id)
 				continue;
 			return zvrf;
 		}
 	}

 	return NULL;
}

static bool has_srv6_nexthop(struct zebra_dplane_ctx *ctx)
{
	struct nexthop *nexthop;

	for (ALL_NEXTHOPS_PTR(dplane_ctx_get_ng(ctx), nexthop))
		if (nexthop->nh_srv6)
			return true;

	return false;
}

static bool has_srv6_sidlist_nexthop(struct zebra_dplane_ctx *ctx)
{
	struct nexthop *nexthop;

	for (ALL_NEXTHOPS_PTR(dplane_ctx_get_ng(ctx), nexthop))
		if (nexthop->nh_srv6 && nexthop->nh_srv6->seg6_segs &&
		    !sid_zero(nexthop->nh_srv6->seg6_segs))
			return true;

	return false;
}

static bool has_srv6_localsid_nexthop(struct zebra_dplane_ctx *ctx)
{
	struct nexthop *nexthop;

	for (ALL_NEXTHOPS_PTR(dplane_ctx_get_ng(ctx), nexthop))
		if (nexthop->nh_srv6 &&
		    nexthop->nh_srv6->seg6local_action != ZEBRA_SEG6_LOCAL_ACTION_UNSPEC)
			return true;

	return false;
}

/*
 * fpmsyncd reads an EVPN route's VNI and router MAC only from inline route
 * nexthops, and zebra's nexthop group messages carry no VxLAN encap, so EVPN
 * routes go out inline with groups on too. True if a nexthop, or one it
 * resolves to, is EVPN: fixed for a next hop entry's life, as zebra never
 * changes an entry's nexthops in place and re-resolves a route on a copy.
 */
static bool nexthops_resolve_to_evpn(const struct nexthop *nexthop)
{
	for (; nexthop; nexthop = nexthop->next)
		if (CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_EVPN) ||
		    nexthops_resolve_to_evpn(nexthop->resolved))
			return true;

	return false;
}

/*
 * A route is judged by the entry it names. On a single recursive nexthop that
 * is the entry the nexthop resolves to (zebra_nhg_resolve()), whose top-level
 * nexthops are the resolved ones. A group is sent with each member resolved
 * (zebra_nhg_nhe2grp()), so the nexthops those resolve to count too.
 */
static bool route_has_evpn_nexthop(struct zebra_dplane_ctx *ctx)
{
	const struct nexthop *nexthop = dplane_ctx_get_ng(ctx)->nexthop;

	if (dplane_ctx_get_nhe_id(ctx) != dplane_ctx_get_nhg_id(ctx))
		while (nexthop && !nexthop->next &&
		       CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_RECURSIVE))
			nexthop = nexthop->resolved;

	return nexthops_resolve_to_evpn(nexthop);
}

/*
 * Whether zebra made this next hop entry a group, as zebra_nhe_find() does.
 * Unlike the group's member count, this does not change over its life.
 */
static bool nhe_is_group(struct zebra_dplane_ctx *ctx)
{
	const struct nexthop *nexthop = dplane_ctx_get_nhe_ng(ctx)->nexthop;

	return dplane_ctx_get_nhe_id(ctx) >= ZEBRA_NHG_PROTO_LOWER ||
	       (nexthop && nexthop->next);
}

/**
 * Resets the SRv6 routes FPM flags so we send all SRv6 routes again.
 */
static void fpm_srv6_route_reset(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	rib_dest_t *dest;
	struct route_node *rn;
	struct route_entry *re;
	struct route_table *rt;
	struct nexthop *nexthop;
	rib_tables_iter_t rt_iter;

	rt_iter.state = RIB_TABLES_ITER_S_INIT;
	while ((rt = rib_tables_iter_next(&rt_iter))) {
		for (rn = route_top(rt); rn; rn = srcdest_route_next(rn)) {
			dest = rib_dest_from_rnode(rn);
			/* Skip bad route entries. */
			if (dest == NULL)
				continue;

			re = dest->selected_fib;
			if (re == NULL)
				continue;

			nexthop = re->nhe->nhg.nexthop;
			if (nexthop && nexthop->nh_srv6 &&
					!sid_zero((const struct seg6_seg_stack *)nexthop->nh_srv6->seg6_segs))
				/* Unset FPM installation flag so it gets installed again. */
				UNSET_FLAG(dest->flags, RIB_DEST_UPDATE_FPM);
		}
	}

	/* Schedule next step: send RIB routes. */
	event_add_event(zrouter.master, fpm_rib_send, fnc, 0, &fnc->t_ribwalk);
}

/*
 * SRv6 localsid change via netlink interface, using a dataplane context object
 *
 * Returns -1 on failure, 0 when the msg doesn't fit entirely in the buffer
 * otherwise the number of bytes written to buf.
 */
static ssize_t netlink_srv6_localsid_msg_encode(int cmd,
					   struct zebra_dplane_ctx *ctx,
					   uint8_t *data, size_t datalen,
					   bool fpm, bool force_nhg)
{
	struct zebra_srv6 *srv6 = zebra_srv6_get_default();
	struct zebra_vrf *zvrf;
	struct listnode *node;
	struct rtattr *nest;
	const struct seg6local_context *seg6local_ctx;
	struct nexthop *nexthop;
	const struct prefix *p;
	struct nlsock *nl;
	int bytelen;
	vrf_id_t vrf_id;
	uint32_t table_id;
	uint32_t action;
	uint32_t block_len, node_len, func_len, arg_len;
	bool is_usid = false;
	struct interface *ifp;

	struct {
		struct nlmsghdr n;
		struct rtmsg r;
		char buf[];
	} *req = (void *)data;

	nexthop = dplane_ctx_get_ng(ctx)->nexthop;
	if (!nexthop || !nexthop->nh_srv6 || nexthop->nh_srv6->seg6local_action == ZEBRA_SEG6_LOCAL_ACTION_UNSPEC)
		return -1;

	p = dplane_ctx_get_dest(ctx);

	if (datalen < sizeof(*req))
		return 0;

	nl = kernel_netlink_nlsock_lookup(dplane_ctx_get_ns_sock(ctx));

	memset(req, 0, sizeof(*req));

	if (p->family != AF_INET6) {
		zlog_err("%s: invalid family: expected %u, got %u", __func__, AF_INET6, p->family);
		return -1;
	}

	bytelen = IPV6_MAX_BYTELEN;

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct rtmsg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	if ((cmd == RTM_NEWSRV6LOCALSID) &&
		(zrouter.zav.v6_rr_semantics))
		req->n.nlmsg_flags |= NLM_F_REPLACE;

	req->n.nlmsg_type = cmd;

	req->n.nlmsg_pid = nl->snl.nl_pid;

	req->r.rtm_family = p->family;
	req->r.rtm_dst_len = p->prefixlen;
	req->r.rtm_scope = RT_SCOPE_UNIVERSE;

	if (cmd == RTM_DELSRV6LOCALSID)
		req->r.rtm_protocol = zebra2proto(dplane_ctx_get_old_type(ctx));
	else
		req->r.rtm_protocol = zebra2proto(dplane_ctx_get_type(ctx));

	if (!nl_attr_put(&req->n, datalen, FPM_SRV6_LOCALSID_SID_VALUE, &p->u.prefix, bytelen))
		return 0;

	/* Table corresponding to this route. */
	table_id = dplane_ctx_get_table(ctx);
	if (!fpm) {
		if (table_id < 256)
			req->r.rtm_table = table_id;
		else {
			req->r.rtm_table = RT_TABLE_UNSPEC;
			if (!nl_attr_put32(&req->n, datalen, RTA_TABLE, table_id))
				return 0;
		}
	} else {
		/* Put vrf if_index instead of table id */
		vrf_id = dplane_ctx_get_vrf(ctx);
		if (vrf_id < 256)
			req->r.rtm_table = vrf_id;
		else {
			req->r.rtm_table = RT_TABLE_UNSPEC;
			if (!nl_attr_put32(&req->n, datalen, RTA_TABLE, vrf_id))
				return 0;
		}
	}

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug(
			"%s: %s %pFX vrf %u(%u)", __func__,
			(cmd == RTM_NEWSRV6LOCALSID) ? "RTM_NEWSRV6LOCALSID" : "RTM_DELSRV6LOCALSID", p, dplane_ctx_get_vrf(ctx),
			table_id);

	seg6local_ctx = &nexthop->nh_srv6->seg6local_ctx;

	nest =
		nl_attr_nest(&req->n, datalen, 
					FPM_SRV6_LOCALSID_FORMAT);

	block_len = nexthop->nh_srv6->seg6local_ctx.block_len;
	node_len = nexthop->nh_srv6->seg6local_ctx.node_len;
	func_len = nexthop->nh_srv6->seg6local_ctx.function_len;
	arg_len = nexthop->nh_srv6->seg6local_ctx.argument_len;

	/*
	 * If block/node/func/arg length are not provided by the srv6 nexthop,
	 * then we use the default values
	 */
	if (block_len == 0 && node_len == 0 && func_len == 0 && arg_len == 0) {
		block_len = DEFAULT_SRV6_LOCALSID_FORMAT_BLOCK_LEN;
		node_len = DEFAULT_SRV6_LOCALSID_FORMAT_NODE_LEN;
		func_len = DEFAULT_SRV6_LOCALSID_FORMAT_FUNCTION_LEN;
		arg_len = DEFAULT_SRV6_LOCALSID_FORMAT_ARGUMENT_LEN;
	}

	if (!nl_attr_put8(
			&req->n, datalen, 
			FPM_SRV6_LOCALSID_FORMAT_BLOCK_LEN,
			block_len))
		return -1;

	if (!nl_attr_put8(
			&req->n, datalen, 
			FPM_SRV6_LOCALSID_FORMAT_NODE_LEN,
			node_len))
		return -1;

	if (!nl_attr_put8(
			&req->n, datalen, 
			FPM_SRV6_LOCALSID_FORMAT_FUNC_LEN,
			func_len))
		return -1;

	if (!nl_attr_put8(
			&req->n, datalen, 
			FPM_SRV6_LOCALSID_FORMAT_ARG_LEN,
			arg_len))
		return -1;

	nl_attr_nest_end(&req->n, nest);

	if (cmd == RTM_DELSRV6LOCALSID)
		return NLMSG_ALIGN(req->n.nlmsg_len);

	is_usid = CHECK_SRV6_FLV_OP(nexthop->nh_srv6->seg6local_ctx.flv.flv_ops, ZEBRA_SEG6_LOCAL_FLV_OP_NEXT_CSID);

	switch (nexthop->nh_srv6->seg6local_action) {
	case ZEBRA_SEG6_LOCAL_ACTION_END:
		action = is_usid ? FPM_SRV6_LOCALSID_ACTION_UN : FPM_SRV6_LOCALSID_ACTION_END;
		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					action))
			return -1;
		break;
	case ZEBRA_SEG6_LOCAL_ACTION_END_X:
		action = is_usid ? FPM_SRV6_LOCALSID_ACTION_UA : FPM_SRV6_LOCALSID_ACTION_END_X;
		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					action))
			return -1;
		if (!nl_attr_put(&req->n, datalen, 
					FPM_SRV6_LOCALSID_NH6, &seg6local_ctx->nh6,
					sizeof(struct in6_addr)))
			return -1;

		ifp = if_lookup_by_index(seg6local_ctx->ifindex, VRF_DEFAULT);
		if (ifp)
			if (!nl_attr_put(&req->n, datalen,
					FPM_SRV6_LOCALSID_IFNAME, ifp->name,
					strlen(ifp->name) + 1))
			return -1;
		break;
	case ZEBRA_SEG6_LOCAL_ACTION_END_T:
		zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
		if (!zvrf)
			return false;

		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					FPM_SRV6_LOCALSID_ACTION_END_T))
			return -1;
		if (!nl_attr_put(&req->n, datalen, 
					FPM_SRV6_LOCALSID_VRFNAME,
					zvrf->vrf->name,
					strlen(zvrf->vrf->name) + 1))
			return -1;
		break;
	case ZEBRA_SEG6_LOCAL_ACTION_END_DX6:
		action = is_usid ? FPM_SRV6_LOCALSID_ACTION_UDX6 : FPM_SRV6_LOCALSID_ACTION_END_DX6;
		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					action))
			return -1;
		if (!nl_attr_put(&req->n, datalen, 
					FPM_SRV6_LOCALSID_NH6, &seg6local_ctx->nh6,
					sizeof(struct in6_addr)))
			return -1;
		break;
	case ZEBRA_SEG6_LOCAL_ACTION_END_DX4:
		action = is_usid ? FPM_SRV6_LOCALSID_ACTION_UDX4 : FPM_SRV6_LOCALSID_ACTION_END_DX4;
		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					action))
			return -1;
		if (!nl_attr_put(&req->n, datalen, 
					FPM_SRV6_LOCALSID_NH4, &seg6local_ctx->nh4,
					sizeof(struct in_addr)))
			return -1;
		break;
	case ZEBRA_SEG6_LOCAL_ACTION_END_DT6:
		zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
		if (!zvrf)
			return false;

		action = is_usid ? FPM_SRV6_LOCALSID_ACTION_UDT6 : FPM_SRV6_LOCALSID_ACTION_END_DT6;
		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					action))
			return -1;
		if (!nl_attr_put(&req->n, datalen, 
					FPM_SRV6_LOCALSID_VRFNAME,
					zvrf->vrf->name,
					strlen(zvrf->vrf->name) + 1))
			return -1;
		break;
	case ZEBRA_SEG6_LOCAL_ACTION_END_DT4:
		zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
		if (!zvrf)
			return false;

		action = is_usid ? FPM_SRV6_LOCALSID_ACTION_UDT4 : FPM_SRV6_LOCALSID_ACTION_END_DT4;
		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					action))
			return -1;
		if (!nl_attr_put(&req->n, datalen, 
					FPM_SRV6_LOCALSID_VRFNAME,
					zvrf->vrf->name,
					strlen(zvrf->vrf->name) + 1))
			return -1;
		break;
	case ZEBRA_SEG6_LOCAL_ACTION_END_DT46:
		zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
		if (!zvrf)
			return false;

		action = is_usid ? FPM_SRV6_LOCALSID_ACTION_UDT46 : FPM_SRV6_LOCALSID_ACTION_END_DT46;
		if (!nl_attr_put32(&req->n, datalen, 
					FPM_SRV6_LOCALSID_ACTION,
					action))
			return -1;
		if (!nl_attr_put(&req->n, datalen, 
					FPM_SRV6_LOCALSID_VRFNAME,
					zvrf->vrf->name,
					strlen(zvrf->vrf->name) + 1))
			return -1;
		break;
	default:
		zlog_err("%s: unsupport seg6local behaviour action=%u",
				__func__,
				nexthop->nh_srv6->seg6local_action);
		return -1;
	}

	return NLMSG_ALIGN(req->n.nlmsg_len);
}
/*
 * SRv6 VPN route change via netlink interface (use nhg) , using a dataplane context object
 *
 * Returns -1 on failure, 0 when the msg doesn't fit entirely in the buffer
 * otherwise the number of bytes written to buf.
 */
static ssize_t netlink_vpn_route_msg_encode(int cmd,
					   struct zebra_dplane_ctx *ctx,
					   uint8_t *data, size_t datalen,
					   bool force_nhg)
{
	struct rtattr *nest;
	struct nexthop *nexthop;
	const struct prefix *p;
	struct nlsock *nl;
	int bytelen;
	vrf_id_t vrf_id;
	uint32_t pic_id = dplane_ctx_get_nhe_id(ctx);
	uint32_t nhg_id = dplane_ctx_get_pic_nhe_id(ctx);
	uint32_t table_id;

	struct {
		struct nlmsghdr n;
		struct rtmsg r;
		char buf[];
	} *req = (void *)data;

	nexthop = dplane_ctx_get_ng(ctx)->nexthop;
	if (!nexthop || !nexthop->nh_srv6 || sid_zero(nexthop->nh_srv6->seg6_segs))
		return -1;

	p = dplane_ctx_get_dest(ctx);

	if (datalen < sizeof(*req))
		return 0;

	nl = kernel_netlink_nlsock_lookup(dplane_ctx_get_ns_sock(ctx));

	memset(req, 0, sizeof(*req));

	bytelen = (p->family == AF_INET ? IPV4_MAX_BYTELEN : IPV6_MAX_BYTELEN);

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct rtmsg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	if ((cmd == RTM_NEWROUTE) &&
	    ((p->family == AF_INET) || zrouter.zav.v6_rr_semantics))
		req->n.nlmsg_flags |= NLM_F_REPLACE;

	if(cmd == RTM_NEWROUTE)
		cmd =RTM_NEWSRV6VPNROUTE;
	else
		cmd = RTM_DELSRV6VPNROUTE;

	req->n.nlmsg_type = cmd;

	req->n.nlmsg_pid = nl->snl.nl_pid;

	req->r.rtm_family = p->family;
	req->r.rtm_dst_len = p->prefixlen;
	req->r.rtm_scope = RT_SCOPE_UNIVERSE;

	if (cmd == RTM_DELSRV6VPNROUTE)
		req->r.rtm_protocol = zebra2proto(dplane_ctx_get_old_type(ctx));
	else
		req->r.rtm_protocol = zebra2proto(dplane_ctx_get_type(ctx));

	req->r.rtm_type = RTN_UNICAST;

	if (!nl_attr_put(&req->n, datalen, RTA_DST, &p->u.prefix, bytelen))
		return 0;

	/* Table corresponding to this route. */
	table_id = dplane_ctx_get_table(ctx);
	/* Put vrf if_index instead of table id */
	vrf_id = dplane_ctx_get_vrf(ctx);
	if (vrf_id < 256)
		req->r.rtm_table = vrf_id;
	else {
		req->r.rtm_table = RT_TABLE_UNSPEC;
		if (!nl_attr_put32(&req->n, datalen, RTA_TABLE, vrf_id))
			return 0;
	}

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug(
			"%s: %s %pFX vrf %u(%u)", __func__,
			nl_msg_type_to_str(cmd), p, dplane_ctx_get_vrf(ctx),
			table_id);

	if (!nl_attr_put16(&req->n, datalen, RTA_ENCAP_TYPE,
				FPM_ROUTE_ENCAP_SRV6))
		return false;
	nest = nl_attr_nest(&req->n, datalen, RTA_ENCAP);
	if (!nest)
		return false;

    if (!nl_attr_put32(&req->n, datalen, FPM_ROUTE_ENCAP_SRV6_PIC_ID, pic_id)){
		return 0;
	}

	if (!nl_attr_put32(&req->n, datalen, FPM_ROUTE_ENCAP_SRV6_NH_ID, nhg_id)){
		return 0;
	}

	nl_attr_nest_end(&req->n, nest);

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

static bool netlink_srv6_vpn_route_msg_encode_multipath(int cmd, struct zebra_dplane_ctx *ctx,
							uint8_t *data, size_t datalen,
							const struct nexthop *nexthop,
							struct nlmsghdr *nlmsg, size_t req_size,
							bool fpm, bool force_nhg)
{
	struct rtattr *nest;
	struct rtnexthop *rtnh;
	struct interface *ifp;
	struct in6_addr encap_src_addr = {};
	struct connected *connected;
	struct vrf *vrf;
	struct prefix *cp;

	rtnh = nl_attr_rtnh(nlmsg, req_size);
	if (rtnh == NULL)
		return false;

	if (!nl_attr_put16(nlmsg, req_size, RTA_ENCAP_TYPE, FPM_ROUTE_ENCAP_SRV6))
		return false;

	nest = nl_attr_nest(nlmsg, req_size, RTA_ENCAP);
	if (!nest)
		return false;

	/*
     * by default, we use the loopback address as encap source address,
     * if it is valid
     */
	ifp = if_lookup_by_name("lo", VRF_DEFAULT);

	if (ifp) {
		vrf = vrf_lookup_by_name(VRF_DEFAULT_NAME);
		if (!vrf)
			return false;

		FOR_ALL_INTERFACES (vrf, ifp) {
			frr_each (if_connected, ifp->connected, connected) {
				cp = connected->address;
				if (cp->family == AF_INET6 &&
				    !IN6_IS_ADDR_LOOPBACK(&cp->u.prefix6) &&
				    !IN6_IS_ADDR_LINKLOCAL(&cp->u.prefix6)) {
					encap_src_addr = cp->u.prefix6;
					break;
				}
			}
		}
	}

	if (!nl_attr_put(nlmsg, req_size, FPM_ROUTE_ENCAP_SRV6_ENCAP_SRC_ADDR, &encap_src_addr,
			 IPV6_MAX_BYTELEN))
		return false;

	if (!nl_attr_put(nlmsg, req_size, FPM_ROUTE_ENCAP_SRV6_VPN_SID,
			 &nexthop->nh_srv6->seg6_segs->seg[0], IPV6_MAX_BYTELEN))
		return false;

	nl_attr_nest_end(nlmsg, nest);

	nl_attr_rtnh_end(nlmsg, rtnh);

	return true;
}

/*
 * SRv6 VPN route change via netlink interface, using a dataplane context object
 *
 * Returns -1 on failure, 0 when the msg doesn't fit entirely in the buffer
 * otherwise the number of bytes written to buf.
 */
static ssize_t netlink_srv6_vpn_route_msg_encode(int cmd,
					   struct zebra_dplane_ctx *ctx,
					   uint8_t *data, size_t datalen,
					   bool fpm, bool force_nhg)
{
	struct rtattr *nest;
	struct nexthop *nexthop;
	const struct prefix *p;
	struct nlsock *nl;
	int bytelen;
	vrf_id_t vrf_id;
	uint32_t table_id;
	struct interface *ifp;
	struct in6_addr encap_src_addr = {};
	struct connected *connected;
	struct vrf *vrf;
	struct prefix *cp;
	unsigned int nexthop_num;

	struct {
		struct nlmsghdr n;
		struct rtmsg r;
		char buf[];
	} *req = (void *)data;

	p = dplane_ctx_get_dest(ctx);

	if (datalen < sizeof(*req))
		return 0;

	nl = kernel_netlink_nlsock_lookup(dplane_ctx_get_ns_sock(ctx));

	memset(req, 0, sizeof(*req));

	bytelen = (p->family == AF_INET ? IPV4_MAX_BYTELEN : IPV6_MAX_BYTELEN);

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct rtmsg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	if ((cmd == RTM_NEWROUTE) &&
		((p->family == AF_INET) || zrouter.zav.v6_rr_semantics))
		req->n.nlmsg_flags |= NLM_F_REPLACE;

	req->n.nlmsg_type = cmd;

	req->n.nlmsg_pid = nl->snl.nl_pid;

	req->r.rtm_family = p->family;
	req->r.rtm_dst_len = p->prefixlen;
	req->r.rtm_scope = RT_SCOPE_UNIVERSE;

	if (cmd == RTM_DELROUTE)
		req->r.rtm_protocol = zebra2proto(dplane_ctx_get_old_type(ctx));
	else
		req->r.rtm_protocol = zebra2proto(dplane_ctx_get_type(ctx));

	req->r.rtm_type = RTN_UNICAST;

	if (!nl_attr_put(&req->n, datalen, RTA_DST, &p->u.prefix, bytelen))
		return 0;

	/* Table corresponding to this route. */
	table_id = dplane_ctx_get_table(ctx);
	if (!fpm) {
		if (table_id < 256)
			req->r.rtm_table = table_id;
		else {
			req->r.rtm_table = RT_TABLE_UNSPEC;
			if (!nl_attr_put32(&req->n, datalen, RTA_TABLE, table_id))
				return 0;
		}
	} else {
		/* Put vrf if_index instead of table id */
		vrf_id = dplane_ctx_get_vrf(ctx);
		if (vrf_id < 256)
			req->r.rtm_table = vrf_id;
		else {
			req->r.rtm_table = RT_TABLE_UNSPEC;
			if (!nl_attr_put32(&req->n, datalen, RTA_TABLE, vrf_id))
				return 0;
		}
	}

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug(
			"%s: %s %pFX vrf %u(%u)", __func__,
			nl_msg_type_to_str(cmd), p, dplane_ctx_get_vrf(ctx),
			table_id);

	/*
	 * Counts the number of nexthops to determine if the route is singlepath
	 * (single nexthop) or multipath (multiple nexthops)
	 */
	nexthop_num = 0;
	for (ALL_NEXTHOPS_PTR(dplane_ctx_get_ng(ctx), nexthop)) {
		if (CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_RECURSIVE))
			continue;
		if (!NEXTHOP_IS_ACTIVE(nexthop->flags))
			continue;

		nexthop_num++;
	}

	/* Multipath case */
	if (nexthop_num > 1) {
		struct rtattr *nest;

		nest = nl_attr_nest(&req->n, datalen, RTA_MULTIPATH);
		if (nest == NULL)
			return 0;

		nexthop_num = 0;
		for (ALL_NEXTHOPS_PTR(dplane_ctx_get_ng(ctx), nexthop)) {
			if (CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_RECURSIVE))
				continue;

			/* Skip non-SRv6 nexthops */
			if (!nexthop->nh_srv6 || sid_zero(nexthop->nh_srv6->seg6_segs))
				continue;

			if (NEXTHOP_IS_ACTIVE(nexthop->flags)) {
				nexthop_num++;

				if (!netlink_srv6_vpn_route_msg_encode_multipath(cmd, ctx, data,
										 datalen, nexthop,
										 &req->n, datalen,
										 fpm, force_nhg))
					return 0;
			}
		}

		nl_attr_nest_end(&req->n, nest);

		if (nexthop_num == 0) {
			if (IS_ZEBRA_DEBUG_FPM)
				zlog_debug("%s: No useful nexthop.", __func__);
		}

		return NLMSG_ALIGN(req->n.nlmsg_len);
	}

	/* Singlepath case */
	nexthop_num = 0;
	for (ALL_NEXTHOPS_PTR(dplane_ctx_get_ng(ctx), nexthop)) {
		if (CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_RECURSIVE))
			continue;
		if (!NEXTHOP_IS_ACTIVE(nexthop->flags))
			continue;
		if (!nexthop->nh_srv6 || sid_zero(nexthop->nh_srv6->seg6_segs))
			continue;

		nexthop_num++;
		break;
	}

	if (nexthop_num == 0) {
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: No useful nexthop.", __func__);

		return NLMSG_ALIGN(req->n.nlmsg_len);
	}

	if (!nl_attr_put16(&req->n, datalen, RTA_ENCAP_TYPE,
				FPM_ROUTE_ENCAP_SRV6))
		return false;
	nest = nl_attr_nest(&req->n, datalen, RTA_ENCAP);
	if (!nest)
		return false;

	/*
	 * by default, we use the loopback address as encap source address,
	 * if it is valid
	 */
	ifp = if_lookup_by_name("lo", VRF_DEFAULT);
	vrf = vrf_lookup_by_name(VRF_DEFAULT_NAME);
	if (!vrf)
		return false;
	if (ifp) {
		FOR_ALL_INTERFACES (vrf, ifp) {
			frr_each (if_connected, ifp->connected, connected) {
				cp = connected->address;
				if (cp->family == AF_INET6 &&
						!IN6_IS_ADDR_LOOPBACK(&cp->u.prefix6) &&
						!IN6_IS_ADDR_LINKLOCAL(&cp->u.prefix6)) {
					encap_src_addr = cp->u.prefix6;
					break;
				}
			}
		}
	}

	if (!nl_attr_put(
			&req->n, datalen, FPM_ROUTE_ENCAP_SRV6_ENCAP_SRC_ADDR,
			&encap_src_addr, IPV6_MAX_BYTELEN))
		return false;
	if (!nl_attr_put(&req->n, datalen, FPM_ROUTE_ENCAP_SRV6_VPN_SID,
				&nexthop->nh_srv6->seg6_segs->seg[0],
				IPV6_MAX_BYTELEN))
		return false;
	nl_attr_nest_end(&req->n, nest);

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

/*
 * SRv6 change via netlink interface, using a dataplane context object
 *
 * Returns -1 on failure, 0 when the msg doesn't fit entirely in the buffer
 * otherwise the number of bytes written to buf.
 */
static ssize_t netlink_srv6_msg_encode(int cmd,
					   struct zebra_dplane_ctx *ctx,
					   uint8_t *data, size_t datalen,
					   bool fpm, bool force_nhg)
{
	struct {
		struct nlmsghdr n;
		struct rtmsg r;
		char buf[];
	} *req = (void *)data;

	if (!has_srv6_nexthop(ctx))
		return -1;

	if (has_srv6_localsid_nexthop(ctx)) {
		if (cmd == RTM_NEWROUTE)
			cmd = RTM_NEWSRV6LOCALSID;
		else if (cmd == RTM_DELROUTE)
			cmd = RTM_DELSRV6LOCALSID;

		if (!netlink_srv6_localsid_msg_encode(
				cmd, ctx, data, datalen, fpm, force_nhg))
			return 0;
	} else if (has_srv6_sidlist_nexthop(ctx)) {
		if(force_nhg){
			if (!netlink_vpn_route_msg_encode(
				cmd, ctx, data, datalen, force_nhg))
				return 0;
		}
		else{
			if (!netlink_srv6_vpn_route_msg_encode(
				cmd, ctx, data, datalen, fpm, force_nhg))
				return 0;
		}

	} else {
		zlog_err(
			"%s: invalid srv6 nexthop", __func__);
		return -1;
	}

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

static int build_label_stack(struct mpls_label_stack *nh_label,
			     mpls_lse_t *out_lse, char *label_buf,
			     size_t label_buf_size)
{
	char label_buf1[MPLS_LABEL_STRLEN];
	int num_labels = 0;

	for (int i = 0; nh_label && i < nh_label->num_labels; i++) {
		if (nh_label->label[i] == MPLS_LABEL_IMPLICIT_NULL)
			continue;

		if (IS_ZEBRA_DEBUG_KERNEL) {
			if (!num_labels)
				snprintf(label_buf, label_buf_size, "label %u",
					 nh_label->label[i]);
			else {
				snprintf(label_buf1, sizeof(label_buf1), "/%u",
					 nh_label->label[i]);
				strlcat(label_buf, label_buf1, label_buf_size);
			}
		}

		out_lse[num_labels] =
			mpls_lse_encode(nh_label->label[i], 0, 0, 0);
		num_labels++;
	}

	return num_labels;
}

static bool proto_nexthops_only(void)
{
	return zebra_nhg_proto_nexthops_only();
}


/* Helper to control use of kernel-level nexthop ids */
static bool kernel_nexthops_supported(void)
{

	return (!vrf_is_backend_netns()
		&& zebra_nhg_kernel_nexthops_enabled());
}

/* Char length to debug ID with */
#define ID_LENGTH 10

static bool _netlink_nexthop_build_group(struct nlmsghdr *n, size_t req_size,
					 uint32_t id,
					 const struct nh_grp *z_grp,
					 const uint8_t count, bool resilient,
					 const struct nhg_resilience *nhgr)
{
	struct nexthop_grp grp[count];
	/* Need space for max group size, "/", and null term */
	char buf[(MULTIPATH_NUM * (ID_LENGTH + 1)) + 1];
	char buf1[ID_LENGTH + 2];

	buf[0] = '\0';

	memset(grp, 0, sizeof(grp));

	if (count) {
		for (int i = 0; i < count; i++) {
			grp[i].id = z_grp[i].id;
			grp[i].weight = z_grp[i].weight - 1;

			if (IS_ZEBRA_DEBUG_KERNEL) {
				if (i == 0)
					snprintf(buf, sizeof(buf1), "group %u",
						 grp[i].id);
				else {
					snprintf(buf1, sizeof(buf1), "/%u",
						 grp[i].id);
					strlcat(buf, buf1, sizeof(buf));
				}
			}
		}
		if (!nl_attr_put(n, req_size, NHA_GROUP, grp,
				 count * sizeof(*grp)))
			return false;

		if (resilient) {
			struct rtattr *nest;

			nest = nl_attr_nest(n, req_size, NHA_RES_GROUP);

			nl_attr_put16(n, req_size, NHA_RES_GROUP_BUCKETS,
				      nhgr->buckets);
			nl_attr_put32(n, req_size, NHA_RES_GROUP_IDLE_TIMER,
				      nhgr->idle_timer * 1000);
			nl_attr_put32(n, req_size,
				      NHA_RES_GROUP_UNBALANCED_TIMER,
				      nhgr->unbalanced_timer * 1000);
			nl_attr_nest_end(n, nest);

			nl_attr_put16(n, req_size, NHA_GROUP_TYPE,
				      NEXTHOP_GRP_TYPE_RES);
		}
	}

	if (IS_ZEBRA_DEBUG_KERNEL)
		zlog_debug("%s: ID (%u): %s", __func__, id, buf);

	return true;
}

/* Is this a proto created NHG? */
static bool is_proto_nhg(uint32_t id, int type)
{
	/* If type is available, use it as the source of truth */
	if (type) {
		if (type != ZEBRA_ROUTE_NHG)
			return true;
		return false;
	}

	if (id >= ZEBRA_NHG_PROTO_LOWER)
		return true;

	return false;
}

static ssize_t fill_seg6ipt_encap_private(char *buffer, size_t buflen,
				  const struct seg6_seg_stack *segs, const struct in6_addr *src,
				  const char *segment_name)
{
	struct seg6_iptunnel_encap_pri *ipt;
	struct ipv6_sr_hdr *srh;
	size_t srhlen;
	int i;

	if (segs->num_segs > SRV6_MAX_SEGS) {
		/* Exceeding maximum supported SIDs */
		zlog_err("%s: Exceeding maximum supported SIDs", __func__);
		return -1;
	}

	srhlen = SRH_BASE_HEADER_LENGTH + SRH_SEGMENT_LENGTH * segs->num_segs;

	if (buflen < (sizeof(struct seg6_iptunnel_encap_pri) + srhlen))
		zlog_err("%s: Buffer too small", __func__);
		return -1;

	memset(buffer, 0, buflen);

	ipt = (struct seg6_iptunnel_encap_pri *)buffer;
	ipt->mode = SEG6_IPTUN_MODE_ENCAP;
	srh = ipt->srh;
	srh->hdrlen = (srhlen >> 3) - 1;
	srh->type = 4;
	srh->segments_left = segs->num_segs - 1;
	srh->first_segment = segs->num_segs - 1;

	for (i = 0; i < segs->num_segs; i++) {
		memcpy(&srh->segments[segs->num_segs - i - 1], &segs->seg[i],
		       sizeof(struct in6_addr));
	}

	if(src != NULL)
	    memcpy(&ipt->src, src, sizeof(struct in6_addr));

	if (segment_name != NULL)
		memcpy(ipt->segment_name, segment_name, SEG6_SEGMENT_NAME_LEN);

	return sizeof(struct seg6_iptunnel_encap_pri) + srhlen;
}

/*
 * Encode pic context
 */
static ssize_t netlink_pic_context_msg_encode(uint16_t cmd,
				   const struct zebra_dplane_ctx *ctx,
				   void *buf, size_t buflen)
{
	struct {
		struct nlmsghdr n;
		struct nhmsg nhm;
		char buf[];
	} *req = buf;

	mpls_lse_t out_lse[MPLS_MAX_LABELS];
	char label_buf[256];
	int num_labels = 0;
	uint32_t id = dplane_ctx_get_nhe_id(ctx);
	int type = dplane_ctx_get_nhe_type(ctx);
	struct rtattr *nest;
	struct zebra_vrf *zvrf;
	uint16_t encap;
	struct nlsock *nl =
		kernel_netlink_nlsock_lookup(dplane_ctx_get_ns_sock(ctx));

	if (!id) {
		zlog_err(
			"Failed trying to update a nexthop group in the kernel that does not have an ID");
		return -1;
	}

	/*
	 * Nothing to do if the kernel doesn't support nexthop objects or
	 * we dont want to install this type of NHG, but FPM may possible to
	 * handle this.
	 */
	if (!kernel_nexthops_supported()) {
		if (IS_ZEBRA_DEBUG_KERNEL || IS_ZEBRA_DEBUG_NHG)
			zlog_debug(
				"%s: nhg_id %u (%s): kernel nexthops not supported, ignoring",
				__func__, id, zebra_route_string(type));
		return 0;
	}

	if (proto_nexthops_only() && !is_proto_nhg(id, type)) {
		if (IS_ZEBRA_DEBUG_KERNEL || IS_ZEBRA_DEBUG_NHG)
			zlog_debug(
				"%s: nhg_id %u (%s): proto-based nexthops only, ignoring",
				__func__, id, zebra_route_string(type));
		return 0;
	}

	label_buf[0] = '\0';

	if (buflen < sizeof(*req))
		return 0;

	memset(req, 0, sizeof(*req));

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct nhmsg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	if (cmd == RTM_NEWNEXTHOP)
	{
		req->n.nlmsg_flags |= NLM_F_REPLACE;
		cmd = RTM_NEWPICCONTEXT;
	}
	else if (cmd == RTM_DELNEXTHOP)
	{
		cmd = RTM_DELPICCONTEXT;
	}

	req->n.nlmsg_type = cmd;
	req->n.nlmsg_pid = nl->snl.nl_pid;

	req->nhm.nh_family = AF_UNSPEC;
	/* TODO: Scope? */

	if (!nl_attr_put32(&req->n, buflen, NHA_ID, id))
		return 0;

	if (cmd == RTM_NEWPICCONTEXT) {
		/*
		 * We distinguish between a "group", which is a collection
		 * of ids, and a singleton nexthop with an id. The
		 * group is installed as an id that just refers to a list of
		 * other ids.
		 */
		if (dplane_ctx_get_nhe_nh_grp_count(ctx)) {
			const struct nexthop_group *nhg;
			const struct nhg_resilience *nhgr;

			nhg = dplane_ctx_get_nhe_ng(ctx);
			nhgr = &nhg->nhgr;
			if (!_netlink_nexthop_build_group(
				    &req->n, buflen, id,
				    dplane_ctx_get_nhe_nh_grp(ctx),
				    dplane_ctx_get_nhe_nh_grp_count(ctx),
				    !!nhgr->buckets, nhgr))
				return 0;
		} else {
			const struct nexthop *nh =
				dplane_ctx_get_nhe_ng(ctx)->nexthop;
			afi_t afi = dplane_ctx_get_nhe_afi(ctx);

			if (afi == AFI_IP)
				req->nhm.nh_family = AF_INET;
			else if (afi == AFI_IP6)
				req->nhm.nh_family = AF_INET6;

			switch (nh->type) {
			case NEXTHOP_TYPE_IPV4:
			case NEXTHOP_TYPE_IPV4_IFINDEX:
				if (!nl_attr_put(&req->n, buflen, NHA_GATEWAY,
						 &nh->gate.ipv4,
						 IPV4_MAX_BYTELEN))
					return 0;
				break;
			case NEXTHOP_TYPE_IPV6:
			case NEXTHOP_TYPE_IPV6_IFINDEX:
				if (!nl_attr_put(&req->n, buflen, NHA_GATEWAY,
						 &nh->gate.ipv6,
						 IPV6_MAX_BYTELEN))
					return 0;
				break;
			case NEXTHOP_TYPE_BLACKHOLE:
				if (!nl_attr_put(&req->n, buflen, NHA_BLACKHOLE,
						 NULL, 0))
					return 0;
				/* Blackhole shouldn't have anymore attributes
				 */
				goto nexthop_done;
			case NEXTHOP_TYPE_IFINDEX:
				/* Don't need anymore info for this */
				break;
			}

			if (!nh->ifindex) {
				zlog_info(
					"Context received for kernel nexthop update without an interface");
				return -1;
			}

			if (!nl_attr_put32(&req->n, buflen, NHA_OIF,
					   nh->ifindex))
				return 0;

			if (CHECK_FLAG(nh->flags, NEXTHOP_FLAG_ONLINK))
				req->nhm.nh_flags |= RTNH_F_ONLINK;

			num_labels =
				build_label_stack(nh->nh_label, out_lse,
						  label_buf, sizeof(label_buf));

			if (num_labels) {
				/* Set the BoS bit */
				out_lse[num_labels - 1] |=
					htonl(1 << MPLS_LS_S_SHIFT);

				/*
				 * TODO: MPLS unsupported for now in kernel.
				 */
				if (req->nhm.nh_family == AF_MPLS)
					goto nexthop_done;

				encap = LWTUNNEL_ENCAP_MPLS;
				if (!nl_attr_put16(&req->n, buflen,
						   NHA_ENCAP_TYPE, encap))
					return 0;
				nest = nl_attr_nest(&req->n, buflen, NHA_ENCAP);
				if (!nest)
					return 0;
				if (!nl_attr_put(
					    &req->n, buflen, MPLS_IPTUNNEL_DST,
					    &out_lse,
					    num_labels * sizeof(mpls_lse_t)))
					return 0;

				nl_attr_nest_end(&req->n, nest);
			}

			if (nh->nh_srv6) {
				if (nh->nh_srv6->seg6local_action !=
				    ZEBRA_SEG6_LOCAL_ACTION_UNSPEC) {
					uint16_t encap;
					struct rtattr *nest;
					const struct seg6local_context *seg6local_ctx;

					req->nhm.nh_family = AF_INET6;
					seg6local_ctx = &nh->nh_srv6->seg6local_ctx;
					encap = LWTUNNEL_ENCAP_SEG6_LOCAL;
					if (!nl_attr_put(&req->n, buflen,
							 NHA_ENCAP_TYPE,
							 &encap,
							 sizeof(uint16_t)))
						return 0;

					nest = nl_attr_nest(&req->n, buflen,
						NHA_ENCAP | NLA_F_NESTED);
					if (!nest)
						return 0;

					switch (nh->nh_srv6->seg6local_action) {
					case ZEBRA_SEG6_LOCAL_ACTION_END:
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END))
							return -1;
						break;
					case ZEBRA_SEG6_LOCAL_ACTION_END_X:
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END_X))
							return -1;
						if (!nl_attr_put(&req->n, buflen,
						    FPM_SRV6_LOCALSID_NH6, &seg6local_ctx->nh6,
							sizeof(struct in6_addr)))
							return -1;
						break;
					case ZEBRA_SEG6_LOCAL_ACTION_END_T:
						zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
						if (!zvrf)
						    return false;
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END_T))
							return -1;
						if (!nl_attr_put(&req->n, buflen,
						    FPM_SRV6_LOCALSID_VRFNAME,
							zvrf->vrf->name,
							strlen(zvrf->vrf->name) + 1))
							return -1;
						break;
					case ZEBRA_SEG6_LOCAL_ACTION_END_DX6:
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END_DX6))
							return -1;
						if (!nl_attr_put(&req->n, buflen,
						    FPM_SRV6_LOCALSID_NH6, &seg6local_ctx->nh6,
							sizeof(struct in6_addr)))
							return -1;
						break;
					case ZEBRA_SEG6_LOCAL_ACTION_END_DX4:
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END_DX4))
							return -1;
						if (!nl_attr_put(&req->n, buflen,
						    FPM_SRV6_LOCALSID_NH6, &seg6local_ctx->nh4,
							sizeof(struct in6_addr)))
							return -1;
						break;
					case ZEBRA_SEG6_LOCAL_ACTION_END_DT6:
						zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
						if (!zvrf)
						    return false;
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END_DT6))
							return -1;
						if (!nl_attr_put(&req->n, buflen,
						    FPM_SRV6_LOCALSID_VRFNAME,
							zvrf->vrf->name,
							strlen(zvrf->vrf->name) + 1))
							return -1;
						break;
					case ZEBRA_SEG6_LOCAL_ACTION_END_DT4:
						zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
						if (!zvrf)
						    return false;
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END_DT4))
							return -1;
						if (!nl_attr_put(&req->n, buflen,
						    FPM_SRV6_LOCALSID_VRFNAME,
							zvrf->vrf->name,
							strlen(zvrf->vrf->name) + 1))
							return -1;
						break;
					case ZEBRA_SEG6_LOCAL_ACTION_END_DT46:
						zvrf = vrf_lookup_by_table_id(seg6local_ctx->table);
						if (!zvrf)
						    return false;
						if (!nl_attr_put32(
							&req->n, buflen,
							FPM_SRV6_LOCALSID_ACTION,
							FPM_SRV6_LOCALSID_ACTION_END_DT46))
							return -1;
						if (!nl_attr_put(&req->n, buflen,
						    FPM_SRV6_LOCALSID_VRFNAME,
							zvrf->vrf->name,
							strlen(zvrf->vrf->name) + 1))
							return -1;
						break;
					default:
						zlog_err("%s: unsupport seg6local behaviour action=%u",
							 __func__, nh->nh_srv6->seg6local_action);
						return 0;
					}

					nl_attr_nest_end(&req->n, nest);
				}


				if (!sid_zero(nh->nh_srv6->seg6_segs)) {
					char tun_buf[4096];
					ssize_t tun_len;
					struct rtattr *nest;

					if (!nl_attr_put16(&req->n, buflen,
					    NHA_ENCAP_TYPE,
					    LWTUNNEL_ENCAP_SEG6))
						return 0;
					nest = nl_attr_nest(&req->n, buflen,
					    NHA_ENCAP | NLA_F_NESTED);
					if (!nest)
						return 0;
					if (!sid_zero_ipv6(&nh->nh_srv6->seg6_src)) {
						tun_len = fill_seg6ipt_encap_private(tun_buf,
						    sizeof(tun_buf),
						    nh->nh_srv6->seg6_segs,
						    &nh->nh_srv6->seg6_src, NULL);
					}
					else {
						tun_len = fill_seg6ipt_encap_private(tun_buf,
					    sizeof(tun_buf),
					    nh->nh_srv6->seg6_segs,
						NULL,NULL);
					}
					if (tun_len < 0)
						return 0;
					if (!nl_attr_put(&req->n, buflen,
							 SEG6_IPTUNNEL_SRH,
							 tun_buf, tun_len))
						return 0;
					nl_attr_nest_end(&req->n, nest);
				}
			}

nexthop_done:

			if (IS_ZEBRA_DEBUG_KERNEL)
				zlog_debug("%s: ID (%u): %pNHv(%d) vrf %s(%u) %s ",
					   __func__, id, nh, nh->ifindex,
					   vrf_id_to_name(nh->vrf_id),
					   nh->vrf_id, label_buf);
		}

		req->nhm.nh_protocol = zebra2proto(type);

	} else if (cmd != RTM_DELPICCONTEXT) {
		zlog_debug(
			"Nexthop group kernel update command (%d) does not exist",
			cmd);
		return -1;
	}

	if (IS_ZEBRA_DEBUG_KERNEL)
		zlog_debug("%s: %s, id=%u", __func__, nl_msg_type_to_str(cmd),
			   id);

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

static ssize_t netlink_sidlist_msg_encode(int cmd,
					   struct zebra_dplane_ctx *ctx,
					   uint8_t *data, size_t datalen)
{
	struct rtattr *nest;
	struct zebra_srv6_sidlist *sidlist;

	struct {
		struct nlmsghdr n;
		struct rtmsg r;
		char buf[];
	} *req = (void *)data;

	sidlist = dplane_ctx_get_sidlist(ctx);

	if (datalen < sizeof(*req))
		return 0;

	memset(req, 0, sizeof(*req));

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct rtmsg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	req->n.nlmsg_type = cmd;
	req->r.rtm_scope = RT_SCOPE_UNIVERSE;
	req->r.rtm_type = RTN_UNICAST;

	if (!nl_attr_put32(&req->n, datalen, RTA_TABLE, sidlist->segment_count_))
		return false;

	nest = nl_attr_nest(&req->n, datalen, RTA_ENCAP);
	if (!nest)
		return false;

	char sidlist_name[SRV6_SEGMENTLIST_NAME_MAX_LENGTH];
	memset(sidlist_name, 0, sizeof(sidlist_name));
	memcpy(sidlist_name, sidlist->sidlist_name_, sizeof(sidlist_name));
	if (!nl_attr_put(
			&req->n, datalen, FPM_ROUTE_ENCAP_SRV6_ENCAP_SIDLIST_NAME,
			sidlist_name, sizeof(sidlist_name)))
		return false;

	struct zebra_srv6_segment_entry segments[SRV6_SID_INDEX_MAX_NUM];
	memset(segments, 0, sizeof(segments));
	for (uint32_t i = 0; i < sidlist->segment_count_; i++) {
		segments[i].index_ = sidlist->segments_[i].index_;
		segments[i].srv6_sid_value_ = sidlist->segments_[i].srv6_sid_value_;
	}
	if (!nl_attr_put(&req->n, datalen, FPM_ROUTE_ENCAP_SRV6_ENCAP_SIDLIST,
				segments, SRV6_SID_INDEX_MAX_NUM * sizeof(struct zebra_srv6_segment_entry)))
		return false;
	nl_attr_nest_end(&req->n, nest);

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

/*
 * Return why a backup nexthop cannot be carried in FPM_RTA_BACKUP_NH, or NULL
 * when it can. The attribute carries plain IP nexthops and SRv6 nexthops with
 * a single SID, the one SID an SRv6 steer route carries. A nexthop that
 * resolved with another encapsulation - a label stack that is pushed on the
 * wire, an SRv6 SID list of more than one SID, a VXLAN/EVPN encap - or that
 * is an SRv6 local SID or a blackhole cannot be expressed. Sending it as a
 * bare gateway would strip its encapsulation and forward engaged backup
 * traffic unencapsulated, so the caller drops it instead.
 *
 * Implicit-null labels are not pushed (see build_label_stack()), so a label
 * stack made only of implicit-null forwards as plain IP and is expressible.
 * EVPN nexthops are detected with NEXTHOP_FLAG_EVPN: nh_encap_type is only
 * set on the primary nexthops, while the flag is kept on backup nexthops.
 */
static const char *fpm_backup_nh_inexpressible(const struct nexthop *nexthop)
{
	int i;

	/* SRv6 first: an SRv6 VPN nexthop also carries the service label
	 * BGP received with the SID, which is not pushed on the wire; the
	 * SRv6 encoders send the SID alone.
	 */
	if (nexthop->nh_srv6 && nexthop->nh_srv6->seg6_segs &&
	    !sid_zero(nexthop->nh_srv6->seg6_segs))
		return nexthop->nh_srv6->seg6_segs->num_segs > 1
			       ? "SRv6 SID list of more than one SID"
			       : NULL;
	if (nexthop->nh_label) {
		for (i = 0; i < nexthop->nh_label->num_labels; i++)
			if (nexthop->nh_label->label[i] != MPLS_LABEL_IMPLICIT_NULL)
				return "MPLS label stack";
	}
	if (nexthop->nh_srv6 &&
	    nexthop->nh_srv6->seg6local_action != ZEBRA_SEG6_LOCAL_ACTION_UNSPEC)
		return "SRv6 local SID";
	if (CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_EVPN) ||
	    nexthop->nh_encap_type == NET_VXLAN)
		return "VXLAN encap";
	if (nexthop->type == NEXTHOP_TYPE_BLACKHOLE)
		return "blackhole";
	return NULL;
}

/*
 * Pick the SRv6 encap source address: the first global IPv6 address found
 * by the same walk the SRv6 route encoders use, or :: when there is none.
 */
static void fpm_srv6_encap_src(struct in6_addr *encap_src_addr)
{
	struct connected *connected;
	struct interface *ifp;
	struct vrf *vrf;
	struct prefix *cp;

	memset(encap_src_addr, 0, sizeof(*encap_src_addr));

	ifp = if_lookup_by_name("lo", VRF_DEFAULT);
	vrf = vrf_lookup_by_name(VRF_DEFAULT_NAME);
	if (!ifp || !vrf)
		return;

	FOR_ALL_INTERFACES (vrf, ifp) {
		frr_each (if_connected, ifp->connected, connected) {
			cp = connected->address;
			if (cp->family == AF_INET6 &&
			    !IN6_IS_ADDR_LOOPBACK(&cp->u.prefix6) &&
			    !IN6_IS_ADDR_LINKLOCAL(&cp->u.prefix6)) {
				*encap_src_addr = cp->u.prefix6;
				break;
			}
		}
	}
}

/*
 * Emit one nexthop as a struct rtnexthop entry inside an already-open RTA
 * nest. Used to populate the FPM_RTA_BACKUP_NH attribute with backup
 * nexthops.
 *
 * Scope: regular IP nexthops (gateway + ifindex + weight + onlink), plus,
 * for an SRv6 nexthop, a nested RTA_ENCAP_TYPE=FPM_ROUTE_ENCAP_SRV6 block
 * with the encap source and the SID, as an SRv6 steer route carries them.
 * The caller drops nexthops that need more (fpm_backup_nh_inexpressible()).
 *
 * route_family is the address family of the route prefix. An IPv6 nexthop
 * on an IPv4 route (RFC 5549) cannot be expressed as an IPv4 RTA_GATEWAY,
 * so it is encoded as a cross-family RTA_VIA {AF_INET6, <v6 addr>},
 * mirroring how zebra encodes the primary nexthops of such routes.
 */
static bool fpm_route_build_rtnh(struct nlmsghdr *nlmsg, size_t buflen,
				 int route_family,
				 const struct nexthop *nexthop)
{
	struct rtnexthop *rtnh;

	rtnh = nl_attr_rtnh(nlmsg, buflen);
	if (rtnh == NULL)
		return false;

	if (CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_ONLINK))
		rtnh->rtnh_flags |= RTNH_F_ONLINK;

	switch (nexthop->type) {
	case NEXTHOP_TYPE_IPV4:
	case NEXTHOP_TYPE_IPV4_IFINDEX:
		if (!nl_attr_put(nlmsg, buflen, RTA_GATEWAY,
				 &nexthop->gate.ipv4, IPV4_MAX_BYTELEN))
			return false;
		break;
	case NEXTHOP_TYPE_IPV6:
	case NEXTHOP_TYPE_IPV6_IFINDEX:
		if (route_family == AF_INET) {
			struct {
				uint16_t family;
				uint8_t addr[IPV6_MAX_BYTELEN];
			} __attribute__((packed)) via = {
				.family = AF_INET6,
			};

			memcpy(via.addr, &nexthop->gate.ipv6,
			       IPV6_MAX_BYTELEN);
			if (!nl_attr_put(nlmsg, buflen, RTA_VIA, &via,
					 sizeof(via)))
				return false;
		} else if (!nl_attr_put(nlmsg, buflen, RTA_GATEWAY,
					&nexthop->gate.ipv6,
					IPV6_MAX_BYTELEN)) {
			return false;
		}
		break;
	case NEXTHOP_TYPE_IFINDEX:
	case NEXTHOP_TYPE_BLACKHOLE:
		break;
	}

	if (nexthop->nh_srv6 && nexthop->nh_srv6->seg6_segs &&
	    !sid_zero(nexthop->nh_srv6->seg6_segs)) {
		struct in6_addr encap_src_addr;
		struct rtattr *nest;

		if (!nl_attr_put16(nlmsg, buflen, RTA_ENCAP_TYPE,
				   FPM_ROUTE_ENCAP_SRV6))
			return false;
		nest = nl_attr_nest(nlmsg, buflen, RTA_ENCAP);
		if (!nest)
			return false;
		fpm_srv6_encap_src(&encap_src_addr);
		if (!nl_attr_put(nlmsg, buflen,
				 FPM_ROUTE_ENCAP_SRV6_ENCAP_SRC_ADDR,
				 &encap_src_addr, IPV6_MAX_BYTELEN))
			return false;
		if (!nl_attr_put(nlmsg, buflen, FPM_ROUTE_ENCAP_SRV6_VPN_SID,
				 &nexthop->nh_srv6->seg6_segs->seg[0],
				 IPV6_MAX_BYTELEN))
			return false;
		nl_attr_nest_end(nlmsg, nest);
	}

	if (nexthop->type != NEXTHOP_TYPE_BLACKHOLE)
		rtnh->rtnh_ifindex = nexthop->ifindex;
	if (nexthop->weight)
		rtnh->rtnh_hops = nexthop->weight - 1;

	nl_attr_rtnh_end(nlmsg, rtnh);
	return true;
}

/*
 * Append a top-level FPM_RTA_BACKUP_NH attribute carrying the route's
 * backup nexthops to a netlink message that has already been populated by
 * zebra's standard route encoder. Primary nexthops continue to be carried
 * in RTA_MULTIPATH (or single-path attrs) by zebra; only the backup set
 * lives in this SONiC-only attribute.
 *
 * No-ops when backup_ng is NULL or empty, and when every nexthop in
 * backup_ng is recursive, inactive or carries an encapsulation the attribute
 * cannot express: the attribute is then absent rather than present-and-empty.
 *
 * A mixed backup set is sent with only its expressible nexthops, so
 * {plain, labeled} shrinks to the plain nexthop rather than losing the whole
 * backup. Dropped nexthops are logged under "debug zebra fpm".
 *
 * Returns the new total message length on success, 0 on buffer overflow.
 *
 * On error mid-loop or empty result, restores nlmsg_len to its pre-nest
 * value so the caller's buffer doesn't carry a half-written or empty
 * attribute.
 */
static ssize_t fpm_append_backup_nexthops(struct nlmsghdr *nlmsg, size_t buflen,
					  int route_family,
					  const struct nexthop_group *backup_ng)
{
	const struct nexthop *nexthop;
	const char *inexpressible;
	struct rtattr *nest;
	uint32_t pre_nest_len;
	unsigned int backup_count = 0;

	if (backup_ng == NULL || backup_ng->nexthop == NULL)
		return NLMSG_ALIGN(nlmsg->nlmsg_len);

	pre_nest_len = nlmsg->nlmsg_len;
	nest = nl_attr_nest(nlmsg, buflen, FPM_RTA_BACKUP_NH);
	if (nest == NULL)
		return 0;

	for (ALL_NEXTHOPS_PTR(backup_ng, nexthop)) {
		if (CHECK_FLAG(nexthop->flags, NEXTHOP_FLAG_RECURSIVE))
			continue;
		if (!NEXTHOP_IS_ACTIVE(nexthop->flags))
			continue;
		inexpressible = fpm_backup_nh_inexpressible(nexthop);
		if (inexpressible) {
			if (IS_ZEBRA_DEBUG_FPM)
				zlog_debug("%s: dropping backup nexthop %pNHv: %s cannot be sent in FPM_RTA_BACKUP_NH",
					   __func__, nexthop, inexpressible);
			continue;
		}
		if (!fpm_route_build_rtnh(nlmsg, buflen, route_family,
					  nexthop)) {
			nlmsg->nlmsg_len = pre_nest_len;
			return 0;
		}
		backup_count++;
	}

	if (backup_count == 0) {
		nlmsg->nlmsg_len = pre_nest_len;
		return NLMSG_ALIGN(nlmsg->nlmsg_len);
	}

	nl_attr_nest_end(nlmsg, nest);

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug("%s: appended FPM_RTA_BACKUP_NH with %u nexthop(s)",
			   __func__, backup_count);

	return NLMSG_ALIGN(nlmsg->nlmsg_len);
}

static ssize_t
dplane_fpm_nl_send_br_port_shl_entries(const struct zebra_dplane_ctx *ctx,
				       uint8_t *nl_buf, size_t nl_buf_len)
{
	size_t i;

	/*
	 * The BR port update to FPM uses the private message extensions
	 * defined in kernel_netlink.h
	 */
	struct {
		struct nlmsghdr n;
		struct evpn_shl_msg e;
		char buf[0];
	} *req = (void *)nl_buf;
	enum dplane_op_e op = dplane_ctx_get_op(ctx);

	if (nl_buf_len < sizeof(*req))
		return -1;

	memset(req, 0, sizeof(*req));

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct evpn_shl_msg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	if (DPLANE_OP_BR_PORT_UPDATE == op) {
		req->n.nlmsg_type = RTM_FPM_ADD_EVPN_SHL;
	} else {
		req->n.nlmsg_type = RTM_FPM_DEL_EVPN_SHL;
	}

	req->e.esm_ifindex = dplane_ctx_get_ifindex(ctx);
	req->e.esm_vid = dplane_ctx_get_br_port_vlan_id(ctx);

	if (dplane_ctx_get_br_port_sph_filter_cnt(ctx) > 0) {
		const struct ipaddr *sph_filters =
			dplane_ctx_get_br_port_sph_filters(ctx);
		for (i = 0; i < dplane_ctx_get_br_port_sph_filter_cnt(ctx);
		     i++) {
			if (IS_IPADDR_V4(&sph_filters[i])) {
				if (!nl_attr_put(&req->n, nl_buf_len,
						 FPM_SHL_IPV4_ADDR,
						 &sph_filters[i].ipaddr_v4,
						 sizeof(sph_filters[i].ipaddr_v4)))
					return 0;
			} else if (IS_IPADDR_V6(&sph_filters[i])) {
				if (!nl_attr_put(&req->n, nl_buf_len,
						 FPM_SHL_IPV6_ADDR,
						 &sph_filters[i].ipaddr_v6,
						 sizeof(sph_filters[i].ipaddr_v6)))
					return 0;
			} else {
				/* Unknown address family in SPH filter; skip. */
				continue;
			}
		}
	}

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

static ssize_t
dplane_fpm_nl_send_br_port_df_entries(const struct zebra_dplane_ctx *ctx,
				      uint8_t *nl_buf, size_t nl_buf_len)
{
	struct {
		struct nlmsghdr n;
		struct evpn_df_msg e;
		char buf[0];
	} *req = (void *)nl_buf;
	enum dplane_op_e op = dplane_ctx_get_op(ctx);

	if (nl_buf_len < sizeof(*req))
		return -1;

	memset(req, 0, sizeof(*req));

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct evpn_df_msg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	req->e.edm_ifindex = dplane_ctx_get_ifindex(ctx);
	req->e.edm_vid = dplane_ctx_get_br_port_vlan_id(ctx);

	if (DPLANE_OP_BR_PORT_UPDATE == op) {
		const uint32_t flags = dplane_ctx_get_br_port_flags(ctx);

		req->n.nlmsg_type = RTM_FPM_ADD_EVPN_DF;
		req->e.edm_non_df = ((flags & DPLANE_BR_PORT_NON_DF) != 0);
	} else {
		req->n.nlmsg_type = RTM_FPM_DEL_EVPN_DF;
	}

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

static ssize_t
dplane_fpm_nl_send_br_port_backup_nhg(const struct zebra_dplane_ctx *ctx,
				      uint8_t *nl_buf, size_t nl_buf_len)
{
	struct {
		struct nlmsghdr n;
		struct evpn_backup_nhg_msg e;
		char buf[0];
	} *req = (void *)nl_buf;

	if (nl_buf_len < sizeof(*req))
		return -1;

	/*
	 * There is currently only a backup NHG per-port, so
	 * only send it on VLAN 0, which represents the entire port.
	 */
	if (dplane_ctx_get_br_port_vlan_id(ctx) != 0)
		return 0;

	memset(req, 0, sizeof(*req));

	req->n.nlmsg_len = NLMSG_LENGTH(sizeof(struct evpn_backup_nhg_msg));
	req->n.nlmsg_flags = NLM_F_CREATE | NLM_F_REQUEST;

	req->e.ebnm_ifindex = dplane_ctx_get_ifindex(ctx);
	req->e.ebnm_backup_nhg_id = dplane_ctx_get_br_port_backup_nhg_id(ctx);

	if (req->e.ebnm_backup_nhg_id > 0) {
		req->n.nlmsg_type = RTM_FPM_ADD_EVPN_ES_BACKUP_NHG;
	} else {
		req->n.nlmsg_type = RTM_FPM_DEL_EVPN_ES_BACKUP_NHG;
	}

	return NLMSG_ALIGN(req->n.nlmsg_len);
}

static ssize_t
dplane_fpm_nl_handle_br_port_update(const struct zebra_dplane_ctx *ctx,
				    uint8_t *nl_buf, size_t nl_buf_len)
{
	ssize_t buf_used = 0;
	ssize_t rv = 0;

	/*
	 * DPLANE_OP_BR_PORT_UPDATE/DELETE is used in the context of
	 * EVPN updates. Encode SHL, DF, and backup NHG messages.
	 * SHL and DF always emit at least an nlmsghdr, so a 0/negative
	 * return signals a hard buffer-too-small failure: abort the
	 * BR_PORT encode rather than enqueue a partial update.
	 */
	rv = dplane_fpm_nl_send_br_port_shl_entries(ctx, nl_buf, nl_buf_len);
	if (rv <= 0)
		return rv;
	buf_used += rv;
	nl_buf += rv;
	nl_buf_len -= rv;

	rv = dplane_fpm_nl_send_br_port_df_entries(ctx, nl_buf, nl_buf_len);
	if (rv <= 0)
		return rv;
	buf_used += rv;
	nl_buf += rv;
	nl_buf_len -= rv;

	/*
	 * Backup NHG is per-port and only emitted on VLAN 0; a 0 return
	 * for VLAN != 0 is intentional. Only treat a negative return as
	 * a hard failure here.
	 */
	rv = dplane_fpm_nl_send_br_port_backup_nhg(ctx, nl_buf, nl_buf_len);
	if (rv < 0)
		return rv;
	buf_used += rv;

	return buf_used;
}

/*
 * The last bridge port messages (split horizon, DF and backup NHG) zebra wrote
 * for each port and VLAN, as encoded. zebra writes them only on a change, so
 * they are sent again after every router MAC walk, which runs on each connect:
 * a change made while the session was down is otherwise lost, and a
 * warm-restart reconcile in fpmsyncd withdraws rows that are not sent again.
 * A delete is kept until a replay has sent it and the output buffer has
 * drained in that session. Taken before obuf_mutex.
 */
DEFINE_MTYPE_STATIC(ZEBRA, FPM_BR_PORT, "FPM bridge port messages");

PREDECL_HASH(fpm_br_ports);

struct fpm_br_port {
	struct fpm_br_ports_item item;
	ifindex_t ifindex;
	uint16_t vid;
	ns_id_t ns_id;
	bool del;
	bool written;		/* the replay wrote it, in obuf_session session */
	uint32_t session;
	uint32_t gen;		/* the replay that sent it, see fpm_br_port_gen */
	uint16_t len;
	uint8_t msg[];
};

static int fpm_br_port_cmp(const struct fpm_br_port *a,
			   const struct fpm_br_port *b)
{
	if (a->ifindex != b->ifindex)
		return a->ifindex < b->ifindex ? -1 : 1;

	return numcmp(a->vid, b->vid);
}

static uint32_t fpm_br_port_hash(const struct fpm_br_port *e)
{
	return jhash_2words((uint32_t)e->ifindex, e->vid, 0x5d1f);
}

DECLARE_HASH(fpm_br_ports, struct fpm_br_port, item, fpm_br_port_cmp,
	     fpm_br_port_hash);

static struct fpm_br_ports_head br_ports = INIT_HASH(br_ports);
static pthread_mutex_t fpm_br_port_mutex = PTHREAD_MUTEX_INITIALIZER;
/* Bumped by every replay; 0 marks a message no replay has sent. */
static uint32_t fpm_br_port_gen;

/* Dataplane thread: records a bridge port write. live: the queue sends it. */
static void fpm_br_port_record(const struct zebra_dplane_ctx *ctx, bool live)
{
	uint8_t buf[1024];
	struct fpm_br_port key = {};
	struct fpm_br_port *e;
	bool del = dplane_ctx_get_op(ctx) == DPLANE_OP_BR_PORT_DELETE;
	ssize_t len;

	key.ifindex = dplane_ctx_get_ifindex(ctx);
	key.vid = dplane_ctx_get_br_port_vlan_id(ctx);
	len = dplane_fpm_nl_handle_br_port_update(ctx, buf, sizeof(buf));

	frr_with_mutex (&fpm_br_port_mutex) {
		e = fpm_br_ports_find(&br_ports, &key);
		if (e) {
			fpm_br_ports_del(&br_ports, e);
			XFREE(MTYPE_FPM_BR_PORT, e);
		}

		if (len <= 0)
			break;

		e = XCALLOC(MTYPE_FPM_BR_PORT, sizeof(*e) + len);
		e->ifindex = key.ifindex;
		e->vid = key.vid;
		e->ns_id = dplane_ctx_get_ns_id(ctx);
		e->del = del;
		e->gen = live ? fpm_br_port_gen : 0;
		e->len = (uint16_t)len;
		memcpy(e->msg, buf, len);
		fpm_br_ports_add(&br_ports, e);
	}
}

/*
 * False when there is no session or the output buffer has no room for it.
 * Otherwise *session is the session it went out in.
 */
static bool fpm_br_port_write(struct fpm_nl_ctx *fnc, const uint8_t *buf,
			      size_t nl_len, uint32_t *session)
{
	uint64_t obytes, obytes_peak;

	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	/* fpm_reconnect() closes the socket under obuf_mutex. */
	if (fnc->socket == -1 || fnc->connecting)
		return false;

	/* fpm_process_queue() takes a context once DPLANE_FPM_NL_BUF_SIZE bytes
	 * are free, and drops it if they are not when fpm_nl_enqueue() writes it,
	 * as the lock is not held in between: leave it that room.
	 */
	if (STREAM_WRITEABLE(fnc->obuf) <
	    DPLANE_FPM_NL_BUF_SIZE + nl_len + FPM_HEADER_SIZE) {
		atomic_fetch_add_explicit(&fnc->counters.buffer_full, 1,
					  memory_order_relaxed);
		return false;
	}

	stream_putc(fnc->obuf, 1);
	stream_putc(fnc->obuf, 1);
	stream_putw(fnc->obuf, (uint16_t)(nl_len + FPM_HEADER_SIZE));
	stream_write(fnc->obuf, buf, nl_len);
	*session = fnc->obuf_session;

	/* As fpm_nl_enqueue() does: fpm_write() subtracts every byte it sends. */
	atomic_fetch_add_explicit(&fnc->counters.obuf_bytes,
				  nl_len + FPM_HEADER_SIZE, memory_order_relaxed);
	obytes = atomic_load_explicit(&fnc->counters.obuf_bytes,
				      memory_order_relaxed);
	obytes_peak = atomic_load_explicit(&fnc->counters.obuf_peak,
					   memory_order_relaxed);
	if (obytes_peak < obytes)
		atomic_store_explicit(&fnc->counters.obuf_peak, obytes,
				      memory_order_relaxed);

	event_add_write(fnc->fthread->master, fpm_write, fnc, fnc->socket,
			&fnc->t_write);
	return true;
}

/* True when the session has written all it queued to the socket. */
static bool fpm_br_port_obuf_drained(struct fpm_nl_ctx *fnc, uint32_t *session)
{
	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	*session = fnc->obuf_session;
	return STREAM_READABLE(fnc->obuf) == 0;
}

static void fpm_br_port_forget(struct fpm_br_port *e)
{
	fpm_br_ports_del(&br_ports, e);
	XFREE(MTYPE_FPM_BR_PORT, e);
}

/*
 * Main thread. Writes every message this replay has not sent yet, and forgets
 * a delete once it has left the output buffer in the session that wrote it:
 * fpm_reconnect() drops the buffer, and the next replay writes it again. An
 * entry for an interface that is gone is forgotten unsent: zebra does not
 * always delete one, and fpmsyncd cannot name the port any more. When the
 * buffer is full, or a delete is still in it, it tries again a second later.
 */
static void fpm_br_port_replay(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	struct fpm_br_port *e;
	struct zebra_ns *zns;
	bool complete = true, waiting = false, drained;
	uint32_t sent = 0, session;

	if (fnc->socket == -1 || fnc->connecting)
		return;

	drained = fpm_br_port_obuf_drained(fnc, &session);

	frr_with_mutex (&fpm_br_port_mutex) {
		frr_each_safe (fpm_br_ports, &br_ports, e) {
			zns = zebra_ns_lookup(e->ns_id);
			if (!zns || !if_lookup_by_index_per_ns(zns, e->ifindex)) {
				fpm_br_port_forget(e);
				continue;
			}
			if (e->gen == fpm_br_port_gen) {
				if (!e->del || !e->written)
					continue;
				if (drained && e->session == session)
					fpm_br_port_forget(e);
				else
					waiting = true;
				continue;
			}
			if (!fpm_br_port_write(fnc, e->msg, e->len,
					       &e->session)) {
				complete = false;
				break;
			}
			sent++;
			e->gen = fpm_br_port_gen;
			e->written = true;
			if (e->del)
				waiting = true;
		}
	}

	if (IS_ZEBRA_DEBUG_FPM)
		zlog_debug("%s: sent %u bridge port updates again%s", __func__,
			   sent, complete ? "" : ", buffer full");

	/* A closed session stops at the socket check; its next connect replays. */
	if (!complete || waiting)
		event_add_timer(zrouter.master, fpm_br_port_replay, fnc, 1,
				&fnc->t_brportwalk);
}

static void fpm_br_port_replay_start(struct event *t)
{
	frr_with_mutex (&fpm_br_port_mutex) {
		if (++fpm_br_port_gen == 0)
			fpm_br_port_gen = 1;
	}
	fpm_br_port_replay(t);
}

/**
 * Encode data plane operation context into netlink and enqueue it in the FPM
 * output buffer.
 *
 * @param fnc the netlink FPM context.
 * @param ctx the data plane operation context data.
 * @return 0 on success or -1 on not enough space.
 */
static int fpm_nl_enqueue(struct fpm_nl_ctx *fnc, struct zebra_dplane_ctx *ctx)
{
	uint8_t nl_buf[DPLANE_FPM_NL_BUF_SIZE];
	size_t nl_buf_len;
	ssize_t rv;
	uint64_t obytes, obytes_peak;
	enum dplane_op_e op = dplane_ctx_get_op(ctx);
	struct nexthop *nexthop;
	bool use_nhg = fnc->use_nhg;

	/*
	 * If we were configured to not use next hop groups, then quit as soon
	 * as possible.
	 */
	if ((!fnc->use_nhg)
	    && (op == DPLANE_OP_NH_DELETE || op == DPLANE_OP_NH_INSTALL
		|| op == DPLANE_OP_NH_UPDATE
		|| op == DPLANE_OP_PIC_CONTEXT_DELETE || op == DPLANE_OP_PIC_CONTEXT_INSTALL
		|| op == DPLANE_OP_PIC_CONTEXT_UPDATE))
			return 0;
 
	/*
	 * Ignore route from default table, because when mgmt port goes down,
	 * zebra will remove the default route and causing ASIC to blackhole IO.
	 */
	if (dplane_ctx_get_table(ctx) == RT_TABLE_DEFAULT) {
		zlog_debug("%s: discard default table route", __func__);
		return 0;
	}

	/* Only a route context holds the nexthop group this reads. */
	if (use_nhg &&
	    (op == DPLANE_OP_ROUTE_INSTALL || op == DPLANE_OP_ROUTE_UPDATE ||
	     op == DPLANE_OP_ROUTE_DELETE) &&
	    route_has_evpn_nexthop(ctx))
		use_nhg = false;

	/*
	 * No route names a group that resolves to EVPN (a route on it has the
	 * same nexthops, so it goes out inline), and fpmsyncd deletes a
	 * NEXTHOP_GROUP_TABLE entry only once a route has named it, so the group
	 * is not sent. Its members still are: the EVPN flag is not part of the
	 * nexthop hash, so a group without it may share them.
	 */
	if ((op == DPLANE_OP_NH_INSTALL || op == DPLANE_OP_NH_UPDATE ||
	     op == DPLANE_OP_NH_DELETE) &&
	    nhe_is_group(ctx) &&
	    nexthops_resolve_to_evpn(dplane_ctx_get_nhe_ng(ctx)->nexthop))
		return 0;

	nl_buf_len = 0;

	/*
	 * If route replace is enabled then directly encode the install which
	 * is going to use `NLM_F_REPLACE` (instead of delete/add operations).
	 */
	if (fnc->use_route_replace && op == DPLANE_OP_ROUTE_UPDATE) {
		nexthop = dplane_ctx_get_ng(ctx)->nexthop;
		if (nexthop && nexthop->nh_srv6) {
			// Don't change op for srv6 yet. Not sure if update
			// semantics will work or not
		} else {
			op = DPLANE_OP_ROUTE_INSTALL;
		}
	}

	switch (op) {
	case DPLANE_OP_ROUTE_UPDATE:
	case DPLANE_OP_ROUTE_DELETE:
		if (has_srv6_nexthop(ctx)) {
			rv = netlink_srv6_msg_encode(RTM_DELROUTE, ctx,
								nl_buf, sizeof(nl_buf),
								true, fnc->use_nhg);
			if (rv <= 0) {
				zlog_err(
					"%s: netlink_srv6_msg_encode failed",
					__func__);
				dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
				return 0;
			}
		} else {
			rv = netlink_route_multipath_msg_encode(RTM_DELROUTE, ctx,
								nl_buf, sizeof(nl_buf),
								true, use_nhg, false);
			if (rv <= 0) {
				flog_err(
					EC_ZEBRA_FPM_ENCODE_FAIL,
					"%s: netlink_route_multipath_msg_encode failed",
					__func__);
				dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
				return 0;
			}
		}

		nl_buf_len = (size_t)rv;

		/* UPDATE operations need a INSTALL, otherwise just quit. */
		if (op == DPLANE_OP_ROUTE_DELETE)
			break;

		/* FALL THROUGH */
	case DPLANE_OP_ROUTE_INSTALL:
		if (has_srv6_nexthop(ctx)) {
			rv = netlink_srv6_msg_encode(
				RTM_NEWROUTE, ctx, &nl_buf[nl_buf_len],
				sizeof(nl_buf) - nl_buf_len, true, fnc->use_nhg);
			if (rv <= 0) {
				zlog_err(
					"%s: netlink_srv6_msg_encode failed",
					__func__);
				dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
				return 0;
			}
		} else {
			rv = netlink_route_multipath_msg_encode(
				RTM_NEWROUTE, ctx, &nl_buf[nl_buf_len],
				sizeof(nl_buf) - nl_buf_len, true, use_nhg,
				fnc->use_route_replace);
			if (rv <= 0) {
				flog_err(
					EC_ZEBRA_FPM_ENCODE_FAIL,
					"%s: netlink_route_multipath_msg_encode failed",
					__func__);
				dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
				return 0;
			}

			/*
			 * BGP PIC backup nexthops ride along as a SONiC-only
			 * top-level attribute (FPM_RTA_BACKUP_NH) appended to
			 * the standard route message. Only route-level
			 * "all-primaries-down" backup pools are emitted; per-NH
			 * protection groups (backup_idx[] association, e.g.
			 * TI-LFA) are skipped so they cannot be misprogrammed
			 * as a route-level pool. No backups is a no-op.
			 */
			const struct nexthop_group *backup_ng = NULL;

			if (dplane_ctx_get_backup_all_primaries_down(ctx))
				backup_ng = dplane_ctx_get_backup_ng(ctx);
			else if (dplane_ctx_get_backup_ng(ctx)->nexthop &&
				 IS_ZEBRA_DEBUG_FPM)
				zlog_debug("%s: skipping per-NH backup group (not encodable over FPM)",
					   __func__);

			rv = fpm_append_backup_nexthops(
				(struct nlmsghdr *)&nl_buf[nl_buf_len],
				sizeof(nl_buf) - nl_buf_len,
				dplane_ctx_get_dest(ctx)->family, backup_ng);
			if (rv <= 0) {
				flog_err(EC_ZEBRA_FPM_ENCODE_FAIL,
					 "%s: fpm_append_backup_nexthops failed", __func__);
				dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
				return 0;
			}
		}

		nl_buf_len += (size_t)rv;

		break;

	case DPLANE_OP_MAC_INSTALL:
	case DPLANE_OP_MAC_DELETE:
		/* FRR to SONiC: remote MACs only, which zebra learnt from BGP
		 * EVPN. Local MACs come from SONiC and are not sent back.
		 */
		if (!CHECK_FLAG(dplane_ctx_mac_get_update_flags(ctx),
				DPLANE_MAC_REMOTE))
			return 0;

		rv = fpm_remote_mac_encode(ctx, nl_buf, sizeof(nl_buf));
		if (rv <= 0) {
			flog_err(EC_ZEBRA_FPM_ENCODE_FAIL,
				 "%s: fpm_mac_encode failed", __func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}

		nl_buf_len = (size_t)rv;
		break;

	case DPLANE_OP_NH_DELETE:
		rv = netlink_nexthop_msg_encode(RTM_DELNEXTHOP, ctx, nl_buf,
						sizeof(nl_buf), true);
		if (rv <= 0) {
			flog_err(EC_ZEBRA_FPM_ENCODE_FAIL,
				 "%s: netlink_nexthop_msg_encode failed", __func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}

		nl_buf_len = (size_t)rv;
		break;
	case DPLANE_OP_NH_INSTALL:
	case DPLANE_OP_NH_UPDATE:
		rv = netlink_nexthop_msg_encode(RTM_NEWNEXTHOP, ctx, nl_buf,
						sizeof(nl_buf), true);
		if (rv <= 0) {
			flog_err(EC_ZEBRA_FPM_ENCODE_FAIL,
				 "%s: netlink_nexthop_msg_encode failed", __func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}

		nl_buf_len = (size_t)rv;
		break;
	case DPLANE_OP_SID_LIST_DELETE:
		rv = netlink_sidlist_msg_encode(
				RTM_DELSIDLIST, ctx, nl_buf, sizeof(nl_buf));
		if (rv <= 0) {
			zlog_err(
				"%s: netlink_srv6_msg_encode failed",
				__func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}
		nl_buf_len += (size_t)rv;
		break;
	case DPLANE_OP_SID_LIST_INSTALL:
	case DPLANE_OP_SID_LIST_UPDATE:
		rv = netlink_sidlist_msg_encode(
				RTM_NEWSIDLIST, ctx, nl_buf, sizeof(nl_buf));
		if (rv <= 0) {
			zlog_err(
				"%s: netlink_srv6_msg_encode failed",
				__func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}
		nl_buf_len += (size_t)rv;
		break;

	case DPLANE_OP_PIC_CONTEXT_DELETE:
		rv = netlink_pic_context_msg_encode(RTM_DELNEXTHOP, ctx, nl_buf,
						sizeof(nl_buf));
		if (rv <= 0) {
			zlog_err("%s: netlink_nexthop_msg_encode failed",
				 __func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}

		nl_buf_len = (size_t)rv;
		break;
	case DPLANE_OP_PIC_CONTEXT_INSTALL:
	case DPLANE_OP_PIC_CONTEXT_UPDATE:
		rv = netlink_pic_context_msg_encode(RTM_NEWNEXTHOP, ctx, nl_buf,
						sizeof(nl_buf));
		if (rv <= 0) {
			zlog_err("%s: netlink_pic_context_msg_encode failed",
				 __func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}

		nl_buf_len = (size_t)rv;
		break;
	case DPLANE_OP_LSP_INSTALL:
	case DPLANE_OP_LSP_UPDATE:
	case DPLANE_OP_LSP_DELETE:
		rv = netlink_lsp_msg_encoder(ctx, nl_buf, sizeof(nl_buf));
		if (rv <= 0) {
			flog_err(EC_ZEBRA_FPM_ENCODE_FAIL,
				 "%s: netlink_lsp_msg_encoder failed", __func__);
			dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}

		nl_buf_len += (size_t)rv;
		break;

	case DPLANE_OP_ADDR_INSTALL:
	case DPLANE_OP_ADDR_UNINSTALL:
		if (strmatch(dplane_ctx_get_ifname(ctx), "lo"))
			event_add_timer(fnc->fthread->master, fpm_srv6_route_reset,
				 fnc, 0, &fnc->t_ribreset);
		break;

	case DPLANE_OP_BR_PORT_UPDATE:
	case DPLANE_OP_BR_PORT_DELETE:
		rv = dplane_fpm_nl_handle_br_port_update(ctx, nl_buf,
							  sizeof(nl_buf));
		if (rv <= 0) {
			if (IS_ZEBRA_DEBUG_FPM)
				zlog_debug("%s: br_port encode returned %zd",
					   __func__, rv);
			dplane_ctx_set_status(ctx,
					     ZEBRA_DPLANE_REQUEST_FAILURE);
			return 0;
		}

		nl_buf_len += (size_t)rv;
		break;

	/* Un-handled by FPM at this time. */
	case DPLANE_OP_PW_INSTALL:
	case DPLANE_OP_PW_UNINSTALL:
	case DPLANE_OP_NEIGH_INSTALL:
	case DPLANE_OP_NEIGH_UPDATE:
	case DPLANE_OP_NEIGH_DELETE:
	case DPLANE_OP_VTEP_ADD:
	case DPLANE_OP_VTEP_DELETE:
	case DPLANE_OP_SYS_ROUTE_ADD:
	case DPLANE_OP_SYS_ROUTE_DELETE:
	case DPLANE_OP_ROUTE_NOTIFY:
	case DPLANE_OP_LSP_NOTIFY:
	case DPLANE_OP_RULE_ADD:
	case DPLANE_OP_RULE_DELETE:
	case DPLANE_OP_RULE_UPDATE:
	case DPLANE_OP_NEIGH_DISCOVER:
	case DPLANE_OP_IPTABLE_ADD:
	case DPLANE_OP_IPTABLE_DELETE:
	case DPLANE_OP_IPSET_ADD:
	case DPLANE_OP_IPSET_DELETE:
	case DPLANE_OP_IPSET_ENTRY_ADD:
	case DPLANE_OP_IPSET_ENTRY_DELETE:
	case DPLANE_OP_NEIGH_IP_INSTALL:
	case DPLANE_OP_NEIGH_IP_DELETE:
	case DPLANE_OP_NEIGH_TABLE_UPDATE:
	case DPLANE_OP_GRE_SET:
	case DPLANE_OP_INTF_ADDR_ADD:
	case DPLANE_OP_INTF_ADDR_DEL:
	case DPLANE_OP_INTF_NETCONFIG:
	case DPLANE_OP_INTF_INSTALL:
	case DPLANE_OP_INTF_UPDATE:
	case DPLANE_OP_INTF_DELETE:
	case DPLANE_OP_INTF_SPEED_GET:
	case DPLANE_OP_TC_QDISC_INSTALL:
	case DPLANE_OP_TC_QDISC_UNINSTALL:
	case DPLANE_OP_TC_CLASS_ADD:
	case DPLANE_OP_TC_CLASS_DELETE:
	case DPLANE_OP_TC_CLASS_UPDATE:
	case DPLANE_OP_TC_FILTER_ADD:
	case DPLANE_OP_TC_FILTER_DELETE:
	case DPLANE_OP_TC_FILTER_UPDATE:
	case DPLANE_OP_SRV6_ENCAP_SRCADDR_SET:
	case DPLANE_OP_NONE:
	case DPLANE_OP_STARTUP_STAGE:
	case DPLANE_OP_VLAN_INSTALL:
	case DPLANE_OP_FDB_READ:
	case DPLANE_OP_NEIGH_READ:
	case DPLANE_OP_TC_QDISC_READ:
	case DPLANE_OP_TC_QDISC_NOTIFY:
		break;

	}

	/* Skip empty enqueues. */
	if (nl_buf_len == 0)
		return 0;

	/* We must know if someday a message goes beyond 65KiB. */
	assert((nl_buf_len + FPM_HEADER_SIZE) <= UINT16_MAX);

	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	/* Check if we have enough buffer space. */
	if (STREAM_WRITEABLE(fnc->obuf) < (nl_buf_len + FPM_HEADER_SIZE)) {
		atomic_fetch_add_explicit(&fnc->counters.buffer_full, 1,
					  memory_order_relaxed);

		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug(
				"%s: buffer full: wants to write %zu but has %zu",
				__func__, nl_buf_len + FPM_HEADER_SIZE,
				STREAM_WRITEABLE(fnc->obuf));

		return -1;
	}

	/*
	 * Fill in the FPM header information.
	 *
	 * See FPM_HEADER_SIZE definition for more information.
	 */
	stream_putc(fnc->obuf, 1);
	stream_putc(fnc->obuf, 1);
	stream_putw(fnc->obuf, nl_buf_len + FPM_HEADER_SIZE);

	/* Write current data. */
	stream_write(fnc->obuf, nl_buf, (size_t)nl_buf_len);

	/* Account number of bytes waiting to be written. */
	atomic_fetch_add_explicit(&fnc->counters.obuf_bytes,
				  nl_buf_len + FPM_HEADER_SIZE,
				  memory_order_relaxed);
	obytes = atomic_load_explicit(&fnc->counters.obuf_bytes,
				      memory_order_relaxed);
	obytes_peak = atomic_load_explicit(&fnc->counters.obuf_peak,
					   memory_order_relaxed);
	if (obytes_peak < obytes)
		atomic_store_explicit(&fnc->counters.obuf_peak, obytes,
				      memory_order_relaxed);

	/* Tell the thread to start writing. */
	event_add_write(fnc->fthread->master, fpm_write, fnc, fnc->socket,
			 &fnc->t_write);

	/* Only remote MACs get this far. */
	if (op == DPLANE_OP_MAC_INSTALL || op == DPLANE_OP_MAC_DELETE)
		fpm_pin_remote_queued(ctx);

	return 0;
}

/*
 * LSP walk/send functions
 */
struct fpm_lsp_arg {
	struct zebra_dplane_ctx *ctx;
	struct fpm_nl_ctx *fnc;
	bool complete;
};

static int fpm_lsp_send_cb(struct hash_bucket *bucket, void *arg)
{
	struct zebra_lsp *lsp = bucket->data;
	struct fpm_lsp_arg *fla = arg;

	/* Skip entries which have already been sent */
	if (CHECK_FLAG(lsp->flags, LSP_FLAG_FPM))
		return HASHWALK_CONTINUE;

	dplane_ctx_reset(fla->ctx);
	dplane_ctx_lsp_init(fla->ctx, DPLANE_OP_LSP_INSTALL, lsp);

	if (fpm_nl_enqueue(fla->fnc, fla->ctx) == -1) {
		fla->complete = false;
		return HASHWALK_ABORT;
	}

	/* Mark entry as sent */
	SET_FLAG(lsp->flags, LSP_FLAG_FPM);
	return HASHWALK_CONTINUE;
}

static void fpm_lsp_send(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	struct zebra_vrf *zvrf = vrf_info_lookup(VRF_DEFAULT);
	struct fpm_lsp_arg fla;

	fla.fnc = fnc;
	fla.ctx = dplane_ctx_alloc();
	fla.complete = true;

	hash_walk(zvrf->lsp_table, fpm_lsp_send_cb, &fla);

	dplane_ctx_fini(&fla.ctx);

	if (fla.complete) {
		WALK_FINISH(fnc, FNE_LSP_FINISHED);

		/* Now move onto routes */
		event_add_timer(zrouter.master, fpm_nhg_reset, fnc, 0,
				 &fnc->t_nhgreset);
	} else {
		/* Didn't finish - reschedule LSP walk */
		event_add_timer(zrouter.master, fpm_lsp_send, fnc, 0,
				 &fnc->t_lspwalk);
	}
}

/*
 * Next hop walk/send functions.
 */
struct fpm_nhg_arg {
	struct zebra_dplane_ctx *ctx;
	struct fpm_nl_ctx *fnc;
	bool complete;
};

static int fpm_nhg_send_cb(struct hash_bucket *bucket, void *arg)
{
	struct nhg_hash_entry *nhe = bucket->data;
	struct fpm_nhg_arg *fna = arg;

	/* This entry was already sent, skip it. */
	if (CHECK_FLAG(nhe->flags, NEXTHOP_GROUP_FPM))
		return HASHWALK_CONTINUE;

	/* Reset ctx to reuse allocated memory, take a snapshot and send it. */
	dplane_ctx_reset(fna->ctx);
	dplane_ctx_nexthop_init(fna->ctx, DPLANE_OP_NH_INSTALL, nhe);
	if (fpm_nl_enqueue(fna->fnc, fna->ctx) == -1) {
		/* Our buffers are full, lets give it some cycles. */
		fna->complete = false;
		return HASHWALK_ABORT;
	}

	/* Mark group as sent, so it doesn't get sent again. */
	SET_FLAG(nhe->flags, NEXTHOP_GROUP_FPM);

	return HASHWALK_CONTINUE;
}

static void fpm_nhg_send(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	struct fpm_nhg_arg fna;

	fna.fnc = fnc;
	fna.ctx = dplane_ctx_alloc();
	fna.complete = true;

	/* Send next hops. */
	if (fnc->use_nhg)
		hash_walk(zrouter.nhgs_id, fpm_nhg_send_cb, &fna);

	/* `free()` allocated memory. */
	dplane_ctx_fini(&fna.ctx);

	/* We are done sending next hops, lets install the routes now. */
	if (fna.complete) {
		WALK_FINISH(fnc, FNE_NHG_FINISHED);
		event_add_timer(zrouter.master, fpm_rib_reset, fnc, 0,
				 &fnc->t_ribreset);
	} else /* Otherwise reschedule next hop group again. */
		event_add_timer(zrouter.master, fpm_nhg_send, fnc, 0,
				 &fnc->t_nhgwalk);
}

/**
 * Send all RIB installed routes to the connected data plane.
 */
static void fpm_rib_send(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	rib_dest_t *dest;
	struct route_node *rn;
	struct route_table *rt;
	struct zebra_dplane_ctx *ctx;
	rib_tables_iter_t rt_iter;

	/* Allocate temporary context for all transactions. */
	ctx = dplane_ctx_alloc();

	rt_iter.state = RIB_TABLES_ITER_S_INIT;
	while ((rt = rib_tables_iter_next(&rt_iter))) {
		for (rn = route_top(rt); rn; rn = srcdest_route_next(rn)) {
			dest = rib_dest_from_rnode(rn);
			/* Skip bad route entries. */
			if (dest == NULL || dest->selected_fib == NULL)
				continue;

			/* Check for already sent routes. */
			if (CHECK_FLAG(dest->flags, RIB_DEST_UPDATE_FPM))
				continue;

			/* Enqueue route install. */
			dplane_ctx_reset(ctx);
			dplane_ctx_route_init(ctx, DPLANE_OP_ROUTE_INSTALL, rn,
					      dest->selected_fib);
			if (fpm_nl_enqueue(fnc, ctx) == -1) {
				/* Free the temporary allocated context. */
				dplane_ctx_fini(&ctx);

				event_add_timer(zrouter.master, fpm_rib_send,
						 fnc, 1, &fnc->t_ribwalk);
				return;
			}

			/* Mark as sent. */
			SET_FLAG(dest->flags, RIB_DEST_UPDATE_FPM);
		}
	}

	/* Free the temporary allocated context. */
	dplane_ctx_fini(&ctx);

	/* All RIB routes sent! */
	WALK_FINISH(fnc, FNE_RIB_FINISHED);

	/* Schedule next event: RMAC reset. */
	event_add_event(zrouter.master, fpm_rmac_reset, fnc, 0,
			 &fnc->t_rmacreset);
}

/*
 * The next three functions will handle RMAC enqueue.
 */
struct fpm_rmac_arg {
	struct zebra_dplane_ctx *ctx;
	struct fpm_nl_ctx *fnc;
	struct zebra_l3vni *zl3vni;
	bool complete;
};

static void fpm_enqueue_rmac_table(struct hash_bucket *bucket, void *arg)
{
	struct fpm_rmac_arg *fra = arg;
	struct zebra_mac *zrmac = bucket->data;
	struct zebra_if *zif = fra->zl3vni->vxlan_if->info;
	const struct zebra_l2info_vxlan *vxl = &zif->l2info.vxl;
	struct zebra_vxlan_vni *vni;
	struct zebra_if *br_zif;
	vlanid_t vid;
	bool sticky;

	/* Entry already sent. */
	if (CHECK_FLAG(zrmac->flags, ZEBRA_MAC_FPM_SENT) || !fra->complete)
		return;

	sticky = !!CHECK_FLAG(zrmac->flags,
			      (ZEBRA_MAC_STICKY | ZEBRA_MAC_REMOTE_DEF_GW));
	br_zif = (struct zebra_if *)(zif->brslave_info.br_if->info);
	vni = zebra_vxlan_if_vni_find(zif, fra->zl3vni->vni);
	vid = IS_ZEBRA_IF_BRIDGE_VLAN_AWARE(br_zif) ? vxl->vni_info.vni.access_vlan : 0;

	dplane_ctx_reset(fra->ctx);
	dplane_ctx_set_op(fra->ctx, DPLANE_OP_MAC_INSTALL);
	dplane_mac_init(fra->ctx, fra->zl3vni->vxlan_if,
			zif->brslave_info.br_if, vid,
			&zrmac->macaddr, vni->vni, &zrmac->fwd_info.r_vtep_ip, sticky,
			0 /*nhg*/, DPLANE_MAC_REMOTE);
	if (fpm_nl_enqueue(fra->fnc, fra->ctx) == -1) {
		event_add_timer(zrouter.master, fpm_rmac_send,
				 fra->fnc, 1, &fra->fnc->t_rmacwalk);
		fra->complete = false;
	}
}

static void fpm_enqueue_l3vni_table(struct hash_bucket *bucket, void *arg)
{
	struct fpm_rmac_arg *fra = arg;
	struct zebra_l3vni *zl3vni = bucket->data;

	fra->zl3vni = zl3vni;
	hash_iterate(zl3vni->rmac_table, fpm_enqueue_rmac_table, fra);
}

struct fpm_rem_mac_walk {
	struct fpm_nl_ctx *fnc;
	struct zebra_vrf *zvrf;
	struct zebra_dplane_ctx *ctx;
	bool complete;
};

/*
 * fpm_process_queue() takes a context once DPLANE_FPM_NL_BUF_SIZE bytes are
 * free and writes it without the lock held in between: leave it that room,
 * on top of this MAC's message.
 */
static bool fpm_rem_mac_obuf_room(struct fpm_nl_ctx *fnc)
{
	frr_mutex_lock_autounlock(&fnc->obuf_mutex);

	return STREAM_WRITEABLE(fnc->obuf) >= 2 * DPLANE_FPM_NL_BUF_SIZE;
}

/*
 * Send a MAC zebra installs as remote the way zebra_evpn_rem_mac_install()
 * writes it. A frozen remote duplicate is skipped as zebra skips it on a
 * remote add; zebra can still have one installed from before the freeze.
 */
static void fpm_rem_mac_replay_mac(struct hash_bucket *bucket, void *arg)
{
	struct fpm_rem_mac_walk *walk = arg;
	struct zebra_mac *zmac = bucket->data;
	struct zebra_evpn *zevpn = zmac->zevpn;
	const struct zebra_if *zif, *br_zif;
	struct zebra_vxlan_vni *vni;
	struct ipaddr vtep_ip = {};
	uint32_t nhg_id = 0;
	vlanid_t vid = 0;
	bool sticky;

	if (!walk->complete || !fpm_mac_sent_remote(zmac) ||
	    CHECK_FLAG(zmac->flags, ZEBRA_MAC_FPM_SENT) || !zevpn->vxlan_if)
		return;

	if (CHECK_FLAG(zmac->flags, ZEBRA_MAC_REMOTE) && walk->zvrf->dad_freeze &&
	    CHECK_FLAG(zmac->flags, ZEBRA_MAC_DUPLICATE))
		return;

	zif = zevpn->vxlan_if->info;
	if (!zif || !zif->brslave_info.br_if)
		return;

	vni = zebra_vxlan_if_vni_find(zif, zevpn->vni);
	if (!vni)
		return;

	if (zmac->es) {
		if (!CHECK_FLAG(zmac->es->flags, ZEBRA_EVPNES_NHG_ACTIVE))
			return;
		nhg_id = zmac->es->nhg_id;
		SET_IPADDR_NONE(&vtep_ip);
	} else {
		vtep_ip = zmac->fwd_info.r_vtep_ip;
	}

	br_zif = zif->brslave_info.br_if->info;
	if (IS_ZEBRA_IF_BRIDGE_VLAN_AWARE(br_zif))
		vid = vni->access_vlan;
	sticky = !!CHECK_FLAG(zmac->flags,
			      (ZEBRA_MAC_STICKY | ZEBRA_MAC_REMOTE_DEF_GW));

	dplane_ctx_reset(walk->ctx);
	dplane_ctx_set_op(walk->ctx, DPLANE_OP_MAC_INSTALL);
	dplane_mac_init(walk->ctx, zevpn->vxlan_if, zif->brslave_info.br_if,
			vid, &zmac->macaddr, vni->vni, &vtep_ip, sticky, nhg_id,
			DPLANE_MAC_REMOTE);
	if (!fpm_rem_mac_obuf_room(walk->fnc) ||
	    fpm_nl_enqueue(walk->fnc, walk->ctx) == -1)
		walk->complete = false;
	else
		SET_FLAG(zmac->flags, ZEBRA_MAC_FPM_SENT);
}

static void fpm_rem_mac_replay_evpn(struct hash_bucket *bucket, void *arg)
{
	struct zebra_evpn *zevpn = bucket->data;

	if (zevpn->mac_table)
		hash_iterate(zevpn->mac_table, fpm_rem_mac_replay_mac, arg);
}

static void fpm_rem_mac_unmark(struct hash_bucket *bucket, void *arg)
{
	struct zebra_mac *zmac = bucket->data;

	UNSET_FLAG(zmac->flags, ZEBRA_MAC_FPM_SENT);
}

static void fpm_rem_mac_unmark_evpn(struct hash_bucket *bucket, void *arg)
{
	struct zebra_evpn *zevpn = bucket->data;

	if (zevpn->mac_table)
		hash_iterate(zevpn->mac_table, fpm_rem_mac_unmark, NULL);
}

/*
 * Every FPM connect, after the router MACs, sends the remote MACs zebra holds:
 * zebra's writes while the session was down were not sent. A full output
 * buffer resumes the walk a second later; ZEBRA_MAC_FPM_SENT marks the MACs
 * already sent. Without mac-ext-learn mode, fpmsyncd leaves the remote MACs
 * to fdbsyncd.
 */
static void fpm_rem_mac_replay(struct event *t)
{
	struct fpm_rem_mac_walk walk = { .fnc = EVENT_ARG(t),
					 .zvrf = zebra_vrf_get_evpn(),
					 .complete = true };

	if (!walk.zvrf || !walk.zvrf->evpn_table)
		return;

	walk.ctx = dplane_ctx_alloc();
	hash_iterate(walk.zvrf->evpn_table, fpm_rem_mac_replay_evpn, &walk);
	dplane_ctx_fini(&walk.ctx);

	if (!walk.complete)
		event_add_timer(zrouter.master, fpm_rem_mac_replay, walk.fnc, 1,
				&walk.fnc->t_remmacwalk);
	else
		hash_iterate(walk.zvrf->evpn_table, fpm_rem_mac_unmark_evpn,
			     NULL);
}

static void fpm_rem_mac_replay_start(struct event *t)
{
	struct zebra_vrf *zvrf = zebra_vrf_get_evpn();

	if (!zebra_mac_ext_learn_mode())
		return;

	/* A walk cut short by a disconnect leaves marks behind. */
	if (zvrf && zvrf->evpn_table)
		hash_iterate(zvrf->evpn_table, fpm_rem_mac_unmark_evpn, NULL);
	fpm_rem_mac_replay(t);
}

static void fpm_rmac_send(struct event *t)
{
	struct fpm_rmac_arg fra;

	fra.fnc = EVENT_ARG(t);
	fra.ctx = dplane_ctx_alloc();
	fra.complete = true;
	hash_iterate(zrouter.l3vni_table, fpm_enqueue_l3vni_table, &fra);
	dplane_ctx_fini(&fra.ctx);

	/* RMAC walk completed. */
	if (fra.complete) {
		WALK_FINISH(fra.fnc, FNE_RMAC_FINISHED);
		/* A retry left from before must not stand in for the replay. */
		event_cancel(&fra.fnc->t_pinwalk);
		event_add_event(zrouter.master, fpm_pin_replay, fra.fnc, 0,
				&fra.fnc->t_pinwalk);
		event_cancel(&fra.fnc->t_brportwalk);
		event_add_event(zrouter.master, fpm_br_port_replay_start,
				fra.fnc, 0, &fra.fnc->t_brportwalk);
		event_cancel(&fra.fnc->t_remmacwalk);
		event_add_event(zrouter.master, fpm_rem_mac_replay_start,
				fra.fnc, 0, &fra.fnc->t_remmacwalk);
	}
}

/*
 * Resets the next hop FPM flags so we send all next hops again.
 */
static void fpm_nhg_reset_cb(struct hash_bucket *bucket, void *arg)
{
	struct nhg_hash_entry *nhe = bucket->data;

	/* Unset FPM installation flag so it gets installed again. */
	UNSET_FLAG(nhe->flags, NEXTHOP_GROUP_FPM);
}

static void fpm_nhg_reset(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);

	hash_iterate(zrouter.nhgs_id, fpm_nhg_reset_cb, NULL);

	/* Schedule next step: send next hop groups. */
	event_add_event(zrouter.master, fpm_nhg_send, fnc, 0, &fnc->t_nhgwalk);
}

/*
 * Resets the LSP FPM flag so we send all LSPs again.
 */
static void fpm_lsp_reset_cb(struct hash_bucket *bucket, void *arg)
{
	struct zebra_lsp *lsp = bucket->data;

	UNSET_FLAG(lsp->flags, LSP_FLAG_FPM);
}

static void fpm_lsp_reset(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	struct zebra_vrf *zvrf = vrf_info_lookup(VRF_DEFAULT);

	hash_iterate(zvrf->lsp_table, fpm_lsp_reset_cb, NULL);

	/* Schedule next step: send LSPs */
	event_add_event(zrouter.master, fpm_lsp_send, fnc, 0, &fnc->t_lspwalk);
}

/**
 * Resets the RIB FPM flags so we send all routes again.
 */
static void fpm_rib_reset(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	rib_dest_t *dest;
	struct route_node *rn;
	struct route_table *rt;
	rib_tables_iter_t rt_iter;

	rt_iter.state = RIB_TABLES_ITER_S_INIT;
	while ((rt = rib_tables_iter_next(&rt_iter))) {
		for (rn = route_top(rt); rn; rn = srcdest_route_next(rn)) {
			dest = rib_dest_from_rnode(rn);
			/* Skip bad route entries. */
			if (dest == NULL)
				continue;

			UNSET_FLAG(dest->flags, RIB_DEST_UPDATE_FPM);
		}
	}

	/* Schedule next step: send RIB routes. */
	event_add_event(zrouter.master, fpm_rib_send, fnc, 0, &fnc->t_ribwalk);
}

/*
 * The next three function will handle RMAC table reset.
 */
static void fpm_unset_rmac_table(struct hash_bucket *bucket, void *arg)
{
	struct zebra_mac *zrmac = bucket->data;

	UNSET_FLAG(zrmac->flags, ZEBRA_MAC_FPM_SENT);
}

static void fpm_unset_l3vni_table(struct hash_bucket *bucket, void *arg)
{
	struct zebra_l3vni *zl3vni = bucket->data;

	hash_iterate(zl3vni->rmac_table, fpm_unset_rmac_table, zl3vni);
}

static void fpm_rmac_reset(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);

	hash_iterate(zrouter.l3vni_table, fpm_unset_l3vni_table, NULL);

	/* Schedule next event: send RMAC entries. */
	event_add_event(zrouter.master, fpm_rmac_send, fnc, 0,
			 &fnc->t_rmacwalk);
}

static void fpm_process_wedged(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);

	zlog_warn("%s: Connection unable to write to peer for over %u seconds, resetting",
		  __func__, DPLANE_FPM_NL_WEDGIE_TIME);

	atomic_fetch_add_explicit(&fnc->counters.connection_errors, 1,
				  memory_order_relaxed);
	FPM_RECONNECT(fnc);
}

static void fpm_process_queue(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	struct zebra_dplane_ctx *ctx;
	bool no_bufs = false;
	uint64_t processed_contexts = 0;

	while (true) {
		size_t writeable_amount;

		frr_with_mutex (&fnc->obuf_mutex) {
			writeable_amount = STREAM_WRITEABLE(fnc->obuf);
		}

		/* No space available yet. */
		if (writeable_amount < DPLANE_FPM_NL_BUF_SIZE) {
			no_bufs = true;
			break;
		}

		/* Dequeue next item or quit processing. */
		frr_with_mutex (&fnc->ctxqueue_mutex) {
			ctx = dplane_ctx_dequeue(&fnc->ctxqueue);
		}
		if (ctx == NULL)
			break;

		/*
		 * Intentionally ignoring the return value
		 * as that we are ensuring that we can write to
		 * the output data in the STREAM_WRITEABLE
		 * check above, so we can ignore the return
		 */
		if (fnc->socket != -1)
			(void)fpm_nl_enqueue(fnc, ctx);

		/* Account the processed entries. */
		processed_contexts++;

		dplane_provider_enqueue_out_ctx(fnc->prov, ctx);
	}

	/* Update count of processed contexts */
	atomic_fetch_add_explicit(&fnc->counters.dplane_contexts,
				  processed_contexts, memory_order_relaxed);

	/* Re-schedule if we ran out of buffer space */
	if (no_bufs) {
		if (processed_contexts)
			event_add_event(fnc->fthread->master, fpm_process_queue, fnc, 0,
					&fnc->t_dequeue);
		else
			event_add_timer_msec(fnc->fthread->master, fpm_process_queue, fnc, 10,
					     &fnc->t_dequeue);
		event_add_timer(fnc->fthread->master, fpm_process_wedged, fnc,
				DPLANE_FPM_NL_WEDGIE_TIME, &fnc->t_wedged);
	} else
		event_cancel(&fnc->t_wedged);

	/*
	 * Let the dataplane thread know if there are items in the
	 * output queue to be processed. Otherwise they may sit
	 * until the dataplane thread gets scheduled for new,
	 * unrelated work.
	 */
	if (processed_contexts)
		dplane_provider_work_ready();
}

/**
 * Handles external (e.g. CLI, data plane or others) events.
 */
static void fpm_process_event(struct event *t)
{
	struct fpm_nl_ctx *fnc = EVENT_ARG(t);
	enum fpm_nl_events event = EVENT_VAL(t);

	switch (event) {
	case FNE_DISABLE:
		zlog_info("%s: manual FPM disable event", __func__);
		fnc->disabled = true;
		atomic_fetch_add_explicit(&fnc->counters.user_disables, 1,
					  memory_order_relaxed);

		/* Call reconnect to disable timers and clean up context. */
		fpm_reconnect(fnc);
		break;

	case FNE_RECONNECT:
		zlog_info("%s: manual FPM reconnect event", __func__);
		fnc->disabled = false;
		atomic_fetch_add_explicit(&fnc->counters.user_configures, 1,
					  memory_order_relaxed);
		fpm_reconnect(fnc);
		break;

	case FNE_RESET_COUNTERS:
		zlog_info("%s: manual FPM counters reset event", __func__);
		memset(&fnc->counters, 0, sizeof(fnc->counters));
		break;

	case FNE_TOGGLE_NHG:
		zlog_info("%s: toggle next hop groups support", __func__);
		fnc->use_nhg = !fnc->use_nhg;
		fpm_reconnect(fnc);
		break;

	case FNE_INTERNAL_RECONNECT:
		fpm_reconnect(fnc);
		break;

	case FNE_NHG_FINISHED:
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: next hop groups walk finished",
				   __func__);
		break;
	case FNE_RIB_FINISHED:
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: RIB walk finished", __func__);
		break;
	case FNE_RMAC_FINISHED:
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: RMAC walk finished", __func__);
		break;
	case FNE_LSP_FINISHED:
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: LSP walk finished", __func__);
		break;
	}
}

/*
 * Data plane functions.
 */
static int fpm_nl_start(struct zebra_dplane_provider *prov)
{
	struct fpm_nl_ctx *fnc;

	fnc = dplane_provider_get_data(prov);
	fnc->fthread = frr_pthread_new(NULL, prov_name, prov_name);
	assert(frr_pthread_run(fnc->fthread, NULL) == 0);
	fnc->ibuf = stream_new(DPLANE_FPM_NL_BUF_SIZE);
	fnc->obuf = stream_new(DPLANE_FPM_NL_BUF_SIZE * 128);
	pthread_mutex_init(&fnc->obuf_mutex, NULL);
	fnc->socket = -1;
	fnc->disabled = true;
	fnc->prov = prov;
	dplane_ctx_q_init(&fnc->ctxqueue);
	pthread_mutex_init(&fnc->ctxqueue_mutex, NULL);

	/* Set default values. */
	fnc->use_nhg = true;
	fnc->use_route_replace = true;

	return 0;
}

static int fpm_nl_finish_early(struct fpm_nl_ctx *fnc)
{
	bool cleaning_p = false;

	/* This is being called in the main pthread: ensure we don't deadlock
	 * with similar code that may be run in the FPM pthread.
	 */
	if (!atomic_compare_exchange_strong_explicit(
		    &fpm_cleaning_up, &cleaning_p, true, memory_order_seq_cst,
		    memory_order_seq_cst))
		return 0;

	/* Disable all events and close socket. */
	event_cancel(&fnc->t_lspreset);
	event_cancel(&fnc->t_lspwalk);
	event_cancel(&fnc->t_nhgreset);
	event_cancel(&fnc->t_nhgwalk);
	event_cancel(&fnc->t_ribreset);
	event_cancel(&fnc->t_ribwalk);
	event_cancel(&fnc->t_rmacreset);
	event_cancel(&fnc->t_rmacwalk);
	event_cancel(&fnc->t_pinwalk);
	event_cancel(&fnc->t_brportwalk);
	event_cancel(&fnc->t_remmacwalk);
	event_cancel(&fnc->t_event);
	event_cancel(&fnc->t_nhg);
	event_cancel_async(fnc->fthread->master, &fnc->t_read, NULL);
	event_cancel_async(fnc->fthread->master, &fnc->t_write, NULL);
	event_cancel_async(fnc->fthread->master, &fnc->t_connect, NULL);

	if (fnc->socket != -1) {
		close(fnc->socket);
		fnc->socket = -1;
	}

	/* Reset the barrier value */
	cleaning_p = true;
	atomic_compare_exchange_strong_explicit(
		&fpm_cleaning_up, &cleaning_p, false, memory_order_seq_cst,
		memory_order_seq_cst);

	return 0;
}

static int fpm_nl_finish_late(struct fpm_nl_ctx *fnc)
{
	struct fpm_hw_mac_entry *e;
	struct fpm_pin *p;
	struct fpm_br_port *bp;

	/* Stop the running thread. */
	frr_pthread_stop(fnc->fthread, NULL);

	/* Free all allocated resources. */
	pthread_mutex_destroy(&fnc->obuf_mutex);
	pthread_mutex_destroy(&fnc->ctxqueue_mutex);
	stream_free(fnc->ibuf);
	stream_free(fnc->obuf);
	free(gfnc);
	gfnc = NULL;

	while ((e = fpm_hw_macs_pop(&hw_macs)))
		XFREE(MTYPE_FPM_HW_MAC, e);
	fpm_hw_macs_fini(&hw_macs);

	while ((p = fpm_mac_pins_pop(&mac_pins))) {
		fpm_pin_work_move(p, NULL);
		XFREE(MTYPE_FPM_MAC_PIN, p);
	}
	fpm_mac_pins_fini(&mac_pins);
	fpm_pin_work_fini(&pins_unwritten);
	fpm_pin_work_fini(&pins_draining);
	atomic_store_explicit(&mac_pin_count, 0, memory_order_relaxed);

	while ((bp = fpm_br_ports_pop(&br_ports)))
		XFREE(MTYPE_FPM_BR_PORT, bp);
	fpm_br_ports_fini(&br_ports);

	return 0;
}

static int fpm_nl_finish(struct zebra_dplane_provider *prov, bool early)
{
	struct fpm_nl_ctx *fnc;

	fnc = dplane_provider_get_data(prov);
	if (early)
		return fpm_nl_finish_early(fnc);

	return fpm_nl_finish_late(fnc);
}

static int fpm_nl_process(struct zebra_dplane_provider *prov)
{
	struct zebra_dplane_ctx *ctx;
	struct fpm_nl_ctx *fnc;
	int counter, limit;
	uint64_t cur_queue = 0, peak_queue = 0, stored_peak_queue;

	fnc = dplane_provider_get_data(prov);
	limit = dplane_provider_get_work_limit(prov);

	frr_with_mutex (&fnc->ctxqueue_mutex) {
		cur_queue = dplane_ctx_queue_count(&fnc->ctxqueue);
	}

	if (cur_queue >= (uint64_t)limit) {
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: Already at a limit(%" PRIu64
				   ") of internal work, hold off",
				   __func__, cur_queue);
		limit = 0;
	} else {
		if (IS_ZEBRA_DEBUG_FPM)
			zlog_debug("%s: current queue is %" PRIu64
				   ", limiting to lesser amount of %" PRIu64,
				   __func__, cur_queue, limit - cur_queue);
		limit -= cur_queue;
	}

	for (counter = 0; counter < limit; counter++) {
		ctx = dplane_provider_dequeue_in_ctx(prov);
		if (ctx == NULL)
			break;

		if ((dplane_ctx_get_op(ctx) == DPLANE_OP_MAC_INSTALL ||
		     dplane_ctx_get_op(ctx) == DPLANE_OP_MAC_DELETE) &&
		    !CHECK_FLAG(dplane_ctx_mac_get_update_flags(ctx),
				DPLANE_MAC_REMOTE))
			fpm_kernel_mac_write(ctx);

		if (dplane_ctx_get_op(ctx) == DPLANE_OP_BR_PORT_UPDATE ||
		    dplane_ctx_get_op(ctx) == DPLANE_OP_BR_PORT_DELETE)
			fpm_br_port_record(ctx, fnc->socket != -1 &&
						!fnc->connecting);

		/*
		 * Skip all notifications if not connected, we'll walk the RIB
		 * anyway.
		 */
		if (fnc->socket != -1 && fnc->connecting == false) {
			enum dplane_op_e op = dplane_ctx_get_op(ctx);

			/*
			 * Skip multicast routes: MRIB routes flow through
			 * the dataplane pipeline but should not be sent to
			 * FPM. Without this filter, MRIB ROUTE_DELETE events
			 * can remove valid unicast routes from APP_DB.
			 */
			if ((op == DPLANE_OP_ROUTE_DELETE ||
			     op == DPLANE_OP_ROUTE_INSTALL ||
			     op == DPLANE_OP_ROUTE_UPDATE) &&
			    dplane_ctx_get_safi(ctx) == SAFI_MULTICAST)
				goto skip;

			frr_with_mutex (&fnc->ctxqueue_mutex) {
				dplane_ctx_enqueue_tail(&fnc->ctxqueue, ctx);
				cur_queue =
					dplane_ctx_queue_count(&fnc->ctxqueue);
			}

			if (peak_queue < cur_queue)
				peak_queue = cur_queue;
			continue;
		}
skip:
		dplane_ctx_set_status(ctx, ZEBRA_DPLANE_REQUEST_SUCCESS);
		dplane_provider_enqueue_out_ctx(prov, ctx);
	}

	/* Update peak queue length, if we just observed a new peak */
	stored_peak_queue = atomic_load_explicit(
		&fnc->counters.ctxqueue_len_peak, memory_order_relaxed);
	if (stored_peak_queue < peak_queue)
		atomic_store_explicit(&fnc->counters.ctxqueue_len_peak,
				      peak_queue, memory_order_relaxed);

	if (cur_queue > 0)
		event_add_event(fnc->fthread->master, fpm_process_queue, fnc, 0,
				&fnc->t_dequeue);

	/* Ensure dataplane thread is rescheduled if we hit the work limit */
	if (counter >= limit)
		dplane_provider_work_ready();

	return 0;
}

static int fpm_nl_new(struct event_loop *tm)
{
	struct zebra_dplane_provider *prov = NULL;
	int rv;

	gfnc = calloc(1, sizeof(*gfnc));
	rv = dplane_provider_register(prov_name, DPLANE_PRIO_POSTPROCESS,
				      DPLANE_PROV_FLAG_THREADED, fpm_nl_start,
				      fpm_nl_process, fpm_nl_finish, gfnc,
				      &prov);

	if (IS_ZEBRA_DEBUG_DPLANE)
		zlog_debug("%s register status: %d", prov_name, rv);

	hook_register(zebra_dplane_mac_read, fpm_dplane_mac_read);
	hook_register(zebra_l3mh_mac_seed, fpm_l3mh_mac_seed);
	hook_register(zebra_dplane_mac_port_flush, fpm_dplane_mac_port_flush);
	hook_register(zebra_dplane_mac_port_up, fpm_dplane_mac_port_up);

	install_node(&fpm_node);
	install_element(ENABLE_NODE, &fpm_show_status_cmd);
	install_element(ENABLE_NODE, &fpm_show_counters_cmd);
	install_element(ENABLE_NODE, &fpm_show_counters_json_cmd);
	install_element(ENABLE_NODE, &fpm_reset_counters_cmd);
	install_element(CONFIG_NODE, &fpm_set_address_cmd);
	install_element(CONFIG_NODE, &no_fpm_set_address_cmd);
	install_element(CONFIG_NODE, &fpm_use_nhg_cmd);
	install_element(CONFIG_NODE, &no_fpm_use_nhg_cmd);
	install_element(CONFIG_NODE, &fpm_use_route_replace_cmd);
	install_element(CONFIG_NODE, &no_fpm_use_route_replace_cmd);

	/* SONiC runs zebra in mac-ext-learn mode only to learn local MACs over FPM. */
	if (zebra_mac_ext_learn_mode())
		zebra_neigh_set_dplane_mac_learning(true);

	return 0;
}

static int fpm_nl_init(void)
{
	hook_register(frr_late_init, fpm_nl_new);
	return 0;
}

FRR_MODULE_SETUP(
	.name = "dplane_fpm_sonic",
	.version = "0.0.1",
	.description = "Data plane plugin for FPM using netlink.",
	.init = fpm_nl_init,
);
