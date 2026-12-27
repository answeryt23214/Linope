#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standalone PUCCI deltaTm prediction program.

Processes PDB structures to recover wild-type sequences, builds mutant
sequences, extracts sequence/structure/mutation features, performs
out-of-fold target encoding, and trains an ensemble neural network to
predict deltaTm for the test split.
"""

import os, re, math, glob, pickle
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

AA3 = {'ALA':'A','ARG':'R','ASN':'N','ASP':'D','CYS':'C','GLN':'Q','GLU':'E','GLY':'G','HIS':'H','ILE':'I','LEU':'L','LYS':'K','MET':'M','PHE':'F','PRO':'P','SER':'S','THR':'T','TRP':'W','TYR':'Y','VAL':'V'}
AA1 = list('ACDEFGHIKLMNPQRSTVWY')
AA1_INDEX = {a:i for i,a in enumerate(AA1)}
AA3_FROM_1 = {v:k for k,v in AA3.items()}

# Amino acid properties
HYDRO = dict(zip(list('ARNDCQEGHILKMFPSTWYV'),
    [1.8,-4.5,-3.5,-3.5,2.5,-3.5,-3.5,-0.4,-3.2,4.5,3.8,-3.9,1.9,2.8,-1.6,-0.8,-0.7,-0.9,-1.3,4.2]))
VOL = dict(zip(list('ARNDCQEGHILKMFPSTWYV'),
    [88.6,173.4,114.1,111.1,108.5,143.8,138.4,60.1,153.2,166.7,166.7,168.6,162.9,189.9,112.7,89.0,116.1,227.8,193.6,140.0]))
CHARGE = dict(zip(AA1, [0,0,-1,-1,0,0,0,0,0.1,0,0,1,0,0,0,0,0,0,0,0]))
POLARITY = dict(zip(AA1, [8.1,13.0,11.6,13.0,5.5,9.2,12.3,9.0,10.4,5.2,4.9,11.3,5.7,5.2,8.0,9.2,8.6,5.4,6.2,5.9]))
MW = dict(zip(AA1, [89.1,121.2,133.1,147.1,103.1,146.2,129.1,57.1,137.1,113.2,113.2,128.2,131.2,149.2,97.1,87.1,101.1,204.2,163.2,99.1]))
AROM = dict(zip(AA1, [0,0,0,0,0,0,0,0,1,0,0,0,0,1,0,0,0,1,1,0]))
HELIX = dict(zip(AA1, [1.42,0.98,0.67,1.01,0.70,1.11,1.51,0.57,1.00,1.08,1.21,1.16,1.45,1.13,0.57,0.77,0.83,1.08,0.69,1.06]))
SHEET = dict(zip(AA1, [0.83,0.93,0.89,0.54,1.19,1.10,0.37,0.75,0.87,1.60,1.30,0.74,1.05,1.38,0.55,0.75,1.19,1.37,1.47,1.70]))
TURN = dict(zip(AA1, [0.66,0.95,1.56,1.46,1.19,0.98,0.74,1.56,0.95,0.47,0.59,1.01,0.60,0.60,1.52,1.43,0.96,0.96,1.14,0.50]))
FLEX = dict(zip(AA1, [0.36,0.53,0.46,0.51,0.35,0.49,0.50,0.54,0.32,0.46,0.37,0.47,0.30,0.31,0.51,0.51,0.44,0.31,0.42,0.39]))
# Tien et al. 2013 max ASA
MAXASA = dict(zip(AA1, [129,274,195,193,167,225,223,104,224,197,201,236,224,240,159,155,172,285,263,174]))
# Zimmerman bulkiness
BULK = dict(zip(AA1, [11.5,14.3,12.8,11.7,13.5,14.5,13.6,3.4,13.7,21.4,21.4,15.7,16.3,19.1,17.4,9.1,15.8,21.6,18.4,21.6]))
# Isoelectric point
PIP = dict(zip(AA1, [6.00,10.76,2.77,3.65,5.07,5.65,3.22,5.97,7.59,6.02,5.98,9.74,5.74,5.48,6.30,5.68,5.60,5.89,5.66,5.96]))

# BLOSUM62 matrix order ARNDCQEGHILKMFPSTWYV
_B62_ORDER = 'ARNDCQEGHILKMFPSTWYV'
_B62_ROWS = [
[ 4,-1,-2,-2, 0,-1,-1, 0,-2,-1,-1,-1,-1,-2,-1, 1, 0,-3,-2, 0],
[-1, 5, 0,-2,-3, 1, 0,-2, 0,-3,-2, 2,-1,-3,-2,-1,-1,-3,-2,-3],
[-2, 0, 6, 1,-3, 0, 0, 0, 1,-3,-3, 0,-2,-3,-2, 1, 0,-4,-2,-3],
[-2,-2, 1, 6,-3, 0, 2,-1,-1,-3,-4,-1,-3,-3,-1, 0,-1,-4,-3,-3],
[ 0,-3,-3,-3, 9,-3,-4,-3,-3,-1,-1,-3,-1,-2,-3,-1,-1,-2,-2,-1],
[-1, 1, 0, 0,-3, 5, 2,-2, 0,-3,-2, 1, 0,-3,-1, 0,-1,-2,-1,-2],
[-1, 0, 0, 2,-4, 2, 5,-2, 0,-3,-3, 1,-2,-3,-1, 0,-1,-3,-2,-2],
[ 0,-2, 0,-1,-3,-2,-2, 6,-2,-4,-4,-2,-3,-3,-2, 0,-2,-2,-3,-3],
[-2, 0, 1,-1,-3, 0, 0,-2, 8,-3,-3,-1,-2,-1,-2,-1,-2,-2, 2,-3],
[-1,-3,-3,-3,-1,-3,-3,-4,-3, 4, 2,-3, 1, 0,-3,-2,-1,-3,-1, 3],
[-1,-2,-3,-4,-1,-2,-3,-4,-3, 2, 4,-2, 2, 0,-3,-2,-1,-2,-1, 1],
[-1, 2, 0,-1,-3, 1, 1,-2,-1,-3,-2, 5,-1,-3,-1, 0,-1,-3,-2,-2],
[-1,-1,-2,-3,-1, 0,-2,-3,-2, 1, 2,-1, 5, 0,-2,-1,-1,-1,-1, 1],
[-2,-3,-3,-3,-2,-3,-3,-3,-1, 0, 0,-3, 0, 6,-4,-2,-2, 1, 3,-1],
[-1,-2,-2,-1,-3,-1,-1,-2,-2,-3,-3,-1,-2,-4, 7,-1,-1,-4,-3,-2],
[ 1,-1, 1, 0,-1, 0, 0, 0,-1,-2,-2, 0,-1,-2,-1, 4, 1,-3,-2,-2],
[ 0,-1, 0,-1,-1,-1,-1,-2,-2,-1,-1,-1,-1,-2,-1, 1, 5,-2,-2, 0],
[-3,-3,-4,-4,-2,-2,-3,-2,-2,-3,-2,-3,-1, 1,-4,-3,-2,11, 2,-3],
[-2,-2,-2,-3,-2,-1,-2,-3, 2,-1,-1,-2,-1, 3,-3,-2,-2, 2, 7,-1],
[ 0,-3,-3,-3,-1,-2,-2,-3,-3, 3, 1,-2, 1,-1,-2,-2, 0,-3,-1, 4],
]
B62 = {}
for i,a in enumerate(_B62_ORDER):
    for j,b in enumerate(_B62_ORDER):
        B62[(a,b)] = _B62_ROWS[i][j]

PROP_NAMES = ['hydro','vol','charge','polarity','mw','arom','helix','sheet','turn','flex','maxasa','bulk','pip']

def props(aa):
    if aa not in AA1_INDEX:
        return [0.0]*len(PROP_NAMES)
    return [HYDRO[aa], VOL[aa], CHARGE[aa], POLARITY[aa], MW[aa], AROM[aa], HELIX[aa], SHEET[aa], TURN[aa], FLEX[aa], MAXASA[aa], BULK[aa], PIP[aa]]

def parse_pdb(path):
    """Parse ATOM records into per-chain residues with atoms. Returns dict chain -> list of residue dicts in order."""
    chains = {}
    tmp = {}
    for line in open(path, errors='ignore'):
        if not line.startswith('ATOM'):
            continue
        aa3 = line[17:20].strip()
        if aa3 not in AA3:
            continue
        alt = line[16]
        if alt not in (' ', 'A', '1'):
            continue
        ch = line[21]
        try:
            rn = int(line[22:26])
        except Exception:
            continue
        ic = line[26].strip()
        atom = line[12:16].strip()
        x = float(line[30:38]); y = float(line[38:46]); z = float(line[46:54])
        key = (ch, rn, ic)
        rec = tmp.get(key)
        if rec is None:
            rec = {'chain':ch,'resnum':rn,'icode':ic,'aa3':aa3,'aa':AA3[aa3],'atoms':{},'coords':[]}
            tmp[key] = rec
        if atom not in rec['atoms']:
            rec['atoms'][atom] = np.array([x,y,z], dtype=np.float32)
        rec['coords'].append([x,y,z])
        # element-ish radius
        e = atom[0]
        rec.setdefault('atom_names',[]).append(atom)
    for key, rec in tmp.items():
        ch = rec['chain']
        chains.setdefault(ch, []).append(rec)
    for ch in chains:
        chains[ch].sort(key=lambda r: (r['resnum'], r['icode']))
        for r in chains[ch]:
            r['coords'] = np.asarray(r['coords'], dtype=np.float32)
            r['ca'] = r['atoms'].get('CA')
            if r['ca'] is None:
                r['ca'] = r['coords'].mean(axis=0)
        # build residue index map
    return chains

def dihedral(p0, p1, p2, p3):
    b0 = p0 - p1
    b1 = p2 - p1
    b2 = p3 - p2
    b1n = b1 / (np.linalg.norm(b1) + 1e-8)
    v = b0 - np.dot(b0, b1n)*b1n
    w = b2 - np.dot(b2, b1n)*b1n
    x = np.dot(v, w)
    y = np.dot(np.cross(b1n, v), w)
    return float(np.degrees(np.arctan2(y, x)))

# precompute sphere points for SASA
def fibonacci_sphere(n=42):
    pts = []
    ga = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        y = 1.0 - (i / float(n - 1)) * 2.0
        r = math.sqrt(max(0.0, 1.0 - y*y))
        theta = ga * i
        pts.append((math.cos(theta)*r, y, math.sin(theta)*r))
    return np.asarray(pts, dtype=np.float32)
SPHERE = fibonacci_sphere(48)
VDW = {'C':1.70,'N':1.55,'O':1.52,'S':1.80,'P':1.80,'H':1.20}
PROBE = 1.4

def atom_radius(name, aa):
    e = name[0]
    return VDW.get(e, 1.70)

class StructureData:
    def __init__(self, path):
        self.chains = parse_pdb(path)
        self.chain_info = {}
        for ch, residues in self.chains.items():
            if not residues:
                continue
            cas = np.array([r['ca'] for r in residues])
            self.chain_info[ch] = {
                'residues': residues,
                'cas': cas,
                'ca_tree': cKDTree(cas),
                'centroid': cas.mean(axis=0),
                'rg': float(np.sqrt(np.mean(np.sum((cas - cas.mean(axis=0))**2, axis=1)))),
            }
        self.site_cache = {}

    def site_features(self, chain, resnum, icode=''):
        key = (chain, int(resnum), icode)
        if key in self.site_cache:
            return self.site_cache[key]
        if chain not in self.chain_info:
            # try case
            if chain.upper() in self.chain_info: chain = chain.upper()
            elif chain.lower() in self.chain_info: chain = chain.lower()
            else:
                self.site_cache[key] = None
                return None
        info = self.chain_info[chain]
        residues = info['residues']
        # find index matching resnum/icode
        idx = None
        for i, r in enumerate(residues):
            if r['resnum'] == int(resnum) and r['icode'] == icode:
                idx = i; break
        if idx is None:
            for i, r in enumerate(residues):
                if r['resnum'] == int(resnum):
                    idx = i; break
        if idx is None:
            self.site_cache[key] = None
            return None
        r = residues[idx]
        ca = r['ca']
        cas = info['cas']; tree = info['ca_tree']; L = len(residues)
        feats = {}
        # CA neighbor counts
        for rad in (5.0, 8.0, 10.0, 12.0, 16.0):
            cnt = len(tree.query_ball_point(ca, rad)) - 1
            feats[f'ca_contacts_{int(rad)}'] = float(cnt)
            feats[f'ca_density_{int(rad)}'] = float(cnt) / max(L, 1)
        # distances to centroid, chain ends
        feats['dist_centroid'] = float(np.linalg.norm(ca - info['centroid']))
        feats['dist_centroid_norm'] = feats['dist_centroid'] / (info['rg'] + 1e-6)
        feats['rg_chain'] = info['rg']
        feats['dist_nterm'] = float(min(idx, L-1-idx))
        feats['dist_nterm_norm'] = feats['dist_nterm'] / max(L, 1)
        feats['is_nterm5'] = float(idx < 5)
        feats['is_cterm5'] = float(idx >= L-5)
        # local CA geometry
        for off in (-4,-3,-2,2,3,4):
            j = idx + off
            if 0 <= j < L:
                feats[f'ca_dist_{off}'] = float(np.linalg.norm(ca - cas[j]))
            else:
                feats[f'ca_dist_{off}'] = 10.0
        # phi/psi
        phi = psi = 0.0
        if 0 < idx < L-1:
            try:
                prev = residues[idx-1]; nxt = residues[idx+1]
                if all(k in prev['atoms'] for k in ('C',)) and all(k in r['atoms'] for k in ('N','CA','C')) and 'N' in nxt['atoms']:
                    phi = dihedral(prev['atoms']['C'], r['atoms']['N'], r['atoms']['CA'], r['atoms']['C'])
                    psi = dihedral(r['atoms']['N'], r['atoms']['CA'], r['atoms']['C'], nxt['atoms']['N'])
            except Exception:
                pass
        feats['phi_sin'] = math.sin(math.radians(phi))
        feats['phi_cos'] = math.cos(math.radians(phi))
        feats['psi_sin'] = math.sin(math.radians(psi))
        feats['psi_cos'] = math.cos(math.radians(psi))
        # rough SS
        is_helix = (-100 < phi < -30) and (-80 < psi < -5)
        is_sheet = (-180 < phi < -45) and ((60 < psi < 180) or (-180 < psi < -150))
        feats['ss_helix'] = float(is_helix)
        feats['ss_sheet'] = float(is_sheet)
        feats['ss_coil'] = float(not is_helix and not is_sheet)
        # residue contacts & SASA using heavy atoms
        # gather all other residues atoms within 10 A of CA (plus residue own atoms)
        nearby_idx = tree.query_ball_point(ca, 12.0)
        own_atoms = []
        for an, xyz in r['atoms'].items():
            own_atoms.append((an, xyz))
        if not own_atoms:
            own_atoms = [('CA', ca)]
        neigh_atoms = [] # (coord, radius)
        contact_res = []
        for j in nearby_idx:
            if j == idx:
                continue
            rj = residues[j]
            # use all atoms if CA within 12 (could be large but okay)
            for an, xyz in rj['atoms'].items():
                if np.linalg.norm(xyz - ca) < 12.0:
                    neigh_atoms.append((xyz, atom_radius(an, rj['aa']), rj['aa']))
            if np.linalg.norm(rj['ca'] - ca) < 8.0:
                contact_res.append(rj)
        # contacts within 8 A for residue atoms
        # compute min atom distance from own atoms to neighbor atoms; count contacting residues and atoms
        n_contacting_res = len(contact_res)
        # CA contacts already computed. Add sidechain atom contact counts.
        all_near_atoms = np.array([x for x,_,_ in neigh_atoms], dtype=np.float32) if neigh_atoms else np.zeros((0,3), dtype=np.float32)
        # count heavy atoms within 5A of any own atom and within 6A of CB/CA
        if len(all_near_atoms) > 0:
            dmat = np.linalg.norm(all_near_atoms[:,None,:] - np.array([x for _,x in own_atoms], dtype=np.float32)[None,:,:], axis=2)
            min_d_own = dmat.min(axis=1)
            atom_contacts_4 = int((min_d_own < 4.0).sum())
            atom_contacts_5 = int((min_d_own < 5.0).sum())
            atom_contacts_6 = int((min_d_own < 6.0).sum())
            feats['atom_contacts_4'] = float(atom_contacts_4)
            feats['atom_contacts_5'] = float(atom_contacts_5)
            feats['atom_contacts_6'] = float(atom_contacts_6)
        else:
            feats['atom_contacts_4'] = 0.0; feats['atom_contacts_5'] = 0.0; feats['atom_contacts_6'] = 0.0
        feats['contact_res_8'] = float(n_contacting_res)
        feats['contact_res_8_norm'] = float(n_contacting_res) / max(L, 1)
        # contact residue properties
        if contact_res:
            for pname in ('hydro','vol','charge','arom','polarity'):
                vals = [props(cr['aa'])[PROP_NAMES.index(pname)] for cr in contact_res]
                feats['contact_'+pname+'_mean'] = float(np.mean(vals))
            # distance-weighted contact property means (CA-distance gaussian)
            dw = []
            for cr in contact_res:
                d = float(np.linalg.norm(cr['ca'] - ca))
                dw.append(math.exp(-0.5*(d/5.0)**2))
            dw = np.asarray(dw, dtype=np.float32)
            dws = float(dw.sum()) + 1e-6
            for pname in ('hydro','vol','charge','arom','polarity'):
                vals = np.asarray([props(cr['aa'])[PROP_NAMES.index(pname)] for cr in contact_res], dtype=np.float32)
                feats['contactw_'+pname+'_mean'] = float((dw*vals).sum()/dws)
            feats['contact_hydrophobic_frac'] = float(np.mean([cr['aa'] in 'AVILMFWC' for cr in contact_res]))
            feats['contact_charged_frac'] = float(np.mean([cr['aa'] in 'DEKRH' for cr in contact_res]))
            feats['contact_aromatic_frac'] = float(np.mean([cr['aa'] in 'FWYH' for cr in contact_res]))
            feats['contact_small_frac'] = float(np.mean([cr['aa'] in 'GAS' for cr in contact_res]))
        else:
            for pname in ('hydro','vol','charge','arom','polarity'):
                feats['contact_'+pname+'_mean'] = 0.0
                feats['contactw_'+pname+'_mean'] = 0.0
            for pname in ('hydrophobic','charged','aromatic','small'):
                feats['contact_'+pname+'_frac'] = 0.0
        # SASA for own residue via Shrake-Rupley against neighbor atoms within 12A
        if len(all_near_atoms) > 0:
            nreq = np.array([x for x,_,_ in neigh_atoms], dtype=np.float32)
            nrad = np.array([rad for _,rad,_ in neigh_atoms], dtype=np.float32) + PROBE
            ntree = cKDTree(nreq)
        else:
            nreq = None; nrad = None; ntree = None
        sasa = 0.0
        sasa_side = 0.0
        for an, xyz in own_atoms:
            rad = atom_radius(an, r['aa']) + PROBE
            pts = xyz[None,:] + SPHERE * rad
            # occluded by neighbor atoms: distance to neighbor center < neighbor_radius
            if ntree is not None:
                # query neighbors within max radius+buffer
                idxs = ntree.query_ball_point(xyz, rad + 3.0)
                if idxs:
                    ncoords = nreq[idxs]; nr = nrad[idxs]
                    # compute squared dist points to neighbor centers
                    d2 = ((pts[:,None,:] - ncoords[None,:,:])**2).sum(axis=2)
                    exposed = np.all(d2 >= (nr[None,:]**2), axis=1)
                    frac = exposed.mean()
                else:
                    frac = 1.0
            else:
                frac = 1.0
            area = frac * 4.0 * math.pi * rad * rad
            sasa += area
            if an not in ('N','CA','C','O','OXT'):
                sasa_side += area
        feats['sasa'] = float(sasa)
        feats['rsa'] = float(sasa / MAXASA.get(r['aa'], 200.0))
        feats['sasa_side'] = float(sasa_side)
        feats['rsa_side'] = float(sasa_side / MAXASA.get(r['aa'], 200.0))
        # sidechain-only SASA rough? total is okay
        # residue type check
        feats['_pdb_aa'] = r['aa']
        feats['_pdb_aa3'] = r['aa3']
        feats['_idx'] = idx
        feats['_L'] = L
        self.site_cache[key] = feats
        return feats

    def sequence(self, chain):
        if chain not in self.chains:
            if chain.upper() in self.chains: chain = chain.upper()
            elif chain.lower() in self.chains: chain = chain.lower()
            else: return None
        return ''.join(r['aa'] for r in self.chains[chain])

    def residue_index(self, chain, resnum, icode=''):
        if chain not in self.chains:
            if chain.upper() in self.chains: chain = chain.upper()
            elif chain.lower() in self.chains: chain = chain.lower()
            else: return None
        residues = self.chains[chain]
        for i, r in enumerate(residues):
            if r['resnum'] == int(resnum) and (not icode or r['icode'] == icode):
                return i
        return None

# numeric parsing helpers
def parse_num(x):
    if pd.isna(x): return np.nan
    if isinstance(x, (int,float,np.number)): return float(x)
    s = str(x).strip()
    if s in ('', '-', 'NA', 'nan', 'None'): return np.nan
    m = re.search(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', s)
    if m:
        try: return float(m.group())
        except: return np.nan
    return np.nan

def parse_bracket_num(x):
    if pd.isna(x): return np.nan
    s = str(x).strip()
    m = re.findall(r'[-+]?\d*\.?\d+', s)
    if m:
        vals = [float(v) for v in m]
        return float(np.mean(vals))
    return np.nan

def load_split(base, split):
    return pd.read_csv(os.path.join(base, f'pucci-proteins_{split}.csv'))

def resolve_pdb_path(base, pdbid):
    pid = str(pdbid).strip().lower()
    cands = [pid, pid.split('_')[0], pid.split('-')[0]]
    for c in cands:
        p = os.path.join(base, 'PDBs', c + '.pdb')
        if os.path.exists(p): return p
    return None

def build_structure_cache(base, pdbids):
    cache = {}
    for pid in sorted(set(str(x).strip().lower() for x in pdbids)):
        path = resolve_pdb_path(base, pid)
        if path is None: continue
        base_id = os.path.splitext(os.path.basename(path))[0].lower()
        if base_id not in cache:
            try:
                cache[base_id] = StructureData(path)
            except Exception as e:
                print('PDB parse error', path, e)
    return cache

def sequence_from_structure(struct, chain):
    if struct is None: return None
    return struct.sequence(chain)

def onehot_aa(aa):
    v = np.zeros(20, dtype=np.float32)
    if aa in AA1_INDEX: v[AA1_INDEX[aa]] = 1.0
    return v

def extract_features(df, struct_cache, base):
    """Build per-row sequence/PDB/mutation features (no target encoding)."""
    n = len(df)
    rows = []
    for r_i, row in enumerate(df.itertuples(index=False)):
        rd = row._asdict() if hasattr(row, '_asdict') else dict(zip(df.columns, row))
        # use pandas row access
        s = df.iloc[r_i]
        pdbid_raw = str(s['PDBid']).strip().lower()
        pid = pdbid_raw.split('_')[0] if pdbid_raw not in struct_cache else pdbid_raw
        if pid not in struct_cache:
            # try base path derived from resolve
            path = resolve_pdb_path(base, pdbid_raw)
            if path:
                pid = os.path.splitext(os.path.basename(path))[0].lower()
        struct = struct_cache.get(pid)
        chain = str(s['Chain']).strip()
        resn = int(s['RESN'])
        wt3 = str(s['RESwt']).strip()
        mut3 = str(s['RESmut']).strip()
        wt = AA3.get(wt3, wt3[:1] if len(wt3)==1 else 'X')
        mut = AA3.get(mut3, mut3[:1] if len(mut3)==1 else 'X')
        feats = {}
        # basic metadata
        Nres = float(s['Nres']) if not pd.isna(s['Nres']) else np.nan
        feats['Nres'] = Nres
        feats['log_Nres'] = math.log1p(max(Nres, 0)) if not np.isnan(Nres) else 0.0
        feats['R_factor'] = parse_num(s.get('R (Å)', np.nan))
        feats['pos'] = float(resn)
        feats['rel_pos'] = float(resn) / max(Nres, 1.0) if not np.isnan(Nres) else 0.5
        feats['pos_from_term'] = min(resn-1, max(Nres-resn, 0)) if not np.isnan(Nres) else 0.0
        feats['rel_term'] = feats['pos_from_term'] / max(Nres, 1.0) if not np.isnan(Nres) else 0.0
        # metadata experimental columns (target-free)
        for col, name in [('ΔΔHmexp','ddH'),('ΔHmexp [wt]','dH_wt'),('ΔΔCPexp ','ddCP'),('ΔCPexp [wt]','dCP_wt'),('ΔΔGexp(T)','ddG'),('T','T')]:
            v = parse_num(s.get(col, np.nan))
            feats[name] = v if not np.isnan(v) else 0.0
            feats[name+'_missing'] = float(np.isnan(v))
        feats['pH'] = parse_bracket_num(s.get('pH', np.nan))
        pHv = feats['pH']
        feats['pH'] = 0.0 if np.isnan(pHv) else pHv
        # mutation type
        feats['mut_wt'] = wt
        feats['mut_mut'] = mut
        feats['is_wt_valid'] = float(wt in AA1_INDEX)
        feats['is_mut_valid'] = float(mut in AA1_INDEX)
        feats['b62'] = float(B62.get((wt, mut), -4))
        pw = props(wt); pm = props(mut)
        for k, pname in enumerate(PROP_NAMES):
            feats[f'wt_{pname}'] = float(pw[k])
            feats[f'mut_{pname}'] = float(pm[k])
            feats[f'd_{pname}'] = float(pm[k] - pw[k])
            feats[f'abs_d_{pname}'] = abs(float(pm[k] - pw[k]))
        feats['abs_b62'] = abs(feats['b62'])
        feats['is_pro_mut'] = float(mut == 'P')
        feats['is_gly_mut'] = float(mut == 'G')
        feats['is_cys_mut'] = float(mut == 'C')
        feats['is_pro_wt'] = float(wt == 'P')
        feats['is_gly_wt'] = float(wt == 'G')
        feats['is_charged_change'] = float(abs(CHARGE.get(mut,0)-CHARGE.get(wt,0)))
        feats['hydro_change_sign'] = float((HYDRO.get(mut,0) > 0) != (HYDRO.get(wt,0) > 0))
        # structure/sequence
        site = None
        if struct is not None:
            site = struct.site_features(chain, resn)
        if site is not None:
            for k, v in site.items():
                if not k.startswith('_'):
                    feats[k] = v
            feats['has_struct'] = 1.0
        else:
            feats['has_struct'] = 0.0
            # fill standard structural names 0
            for rad in (5,8,10,12,16):
                feats[f'ca_contacts_{rad}'] = 0.0
                feats[f'ca_density_{rad}'] = 0.0
            for k in ('dist_centroid','dist_centroid_norm','rg_chain','dist_nterm','dist_nterm_norm','is_nterm5','is_cterm5',
                      'ca_dist_-4','ca_dist_-3','ca_dist_-2','ca_dist_2','ca_dist_3','ca_dist_4',
                      'phi_sin','phi_cos','psi_sin','psi_cos','ss_helix','ss_sheet','ss_coil',
                      'atom_contacts_4','atom_contacts_5','atom_contacts_6','contact_res_8','contact_res_8_norm',
                      'sasa','rsa','sasa_side','rsa_side'):
                feats[k] = 0.0
            for pname in ('hydro','vol','charge','arom','polarity'):
                feats['contact_'+pname+'_mean'] = 0.0
                feats['contactw_'+pname+'_mean'] = 0.0
            for pname in ('hydrophobic','charged','aromatic','small'):
                feats['contact_'+pname+'_frac'] = 0.0
        # sequence features from PDB chain sequence
        seq = sequence_from_structure(struct, chain)
        seq_len = len(seq) if seq else 0
        feats['seq_len'] = float(seq_len)
        # find residue index in sequence
        if seq is not None:
            idx = struct.residue_index(chain, resn)
        else:
            idx = None
        if seq and idx is not None and 0 <= idx < len(seq):
            feats['seq_pos_valid'] = 1.0
            # verify wt
            feats['seq_wt_match'] = float(seq[idx] == wt)
            # mutated sequence
            mut_seq = seq[:idx] + mut + seq[idx+1:]
            feats['seq_len_diff'] = float(len(mut_seq) - len(seq))
            # window feature summaries
            for half in (2, 5, 10):
                lo = max(0, idx-half); hi = min(len(seq), idx+half+1)
                w = seq[lo:hi]
                for pname in ('hydro','vol','charge','arom','helix','sheet','turn','flex'):
                    vals = [props(a)[PROP_NAMES.index(pname)] for a in w]
                    feats[f'win{half}_{pname}_mean'] = float(np.mean(vals))
                feats[f'win{half}_hydrophobic_frac'] = float(np.mean([a in 'AVILMFWC' for a in w]))
                feats[f'win{half}_charged_frac'] = float(np.mean([a in 'DEKRH' for a in w]))
                feats[f'win{half}_polar_frac'] = float(np.mean([a in 'STNQCYH' for a in w]))
                feats[f'win{half}_aromatic_frac'] = float(np.mean([a in 'FWYH' for a in w]))
                feats[f'win{half}_small_frac'] = float(np.mean([a in 'GAS' for a in w]))
                feats[f'win{half}_pro_gly_frac'] = float(np.mean([a in 'PG' for a in w]))
                feats[f'win{half}_cys_frac'] = float(np.mean([a == 'C' for a in w]))
                # sequence entropy
                arr = np.array([AA1_INDEX.get(a, 0) for a in w])
                if len(w) > 1:
                    _, counts = np.unique(np.array(list(w)), return_counts=True)
                    probs = counts / counts.sum()
                    feats[f'win{half}_entropy'] = float(-np.sum(probs * np.log(probs + 1e-9)))
                else:
                    feats[f'win{half}_entropy'] = 0.0
            # neighbors +-1..+-4 properties
            for off in (-4,-3,-2,-1,1,2,3,4):
                j = idx + off
                a = seq[j] if 0 <= j < len(seq) else 'X'
                p = props(a)
                feats[f'nb{off}_hydro'] = p[0]
                feats[f'nb{off}_vol'] = p[1]
                feats[f'nb{off}_charge'] = p[2]
                feats[f'nb{off}_helix'] = p[6]
                feats[f'nb{off}_sheet'] = p[7]
                feats[f'nb{off}_arom'] = p[5]
            # full sequence composition properties
            allp = [props(a) for a in seq]
            for k, pname in enumerate(PROP_NAMES):
                feats[f'full_{pname}_mean'] = float(np.mean([p[k] for p in allp]))
            feats['full_charged_frac'] = float(np.mean([a in 'DEKRH' for a in seq]))
            feats['full_hydrophobic_frac'] = float(np.mean([a in 'AVILMFWC' for a in seq]))
            feats['full_aromatic_frac'] = float(np.mean([a in 'FWYH' for a in seq]))
            # relative local density of hydrophobic etc in window
            # differences upon mutation in window summary are just center diff scaled, already covered
        else:
            feats['seq_pos_valid'] = 0.0
            feats['seq_wt_match'] = 0.0
            feats['seq_len_diff'] = 0.0
            for half in (2,5,10):
                for pname in ('hydro','vol','charge','arom','helix','sheet','turn','flex'):
                    feats[f'win{half}_{pname}_mean'] = 0.0
                for suf in ('hydrophobic_frac','charged_frac','polar_frac','aromatic_frac','small_frac','pro_gly_frac','cys_frac','entropy'):
                    feats[f'win{half}_{suf}'] = 0.0
            for off in (-4,-3,-2,-1,1,2,3,4):
                for pname in ('hydro','vol','charge','helix','sheet','arom'):
                    feats[f'nb{off}_{pname}'] = 0.0
            for k, pname in enumerate(PROP_NAMES):
                feats[f'full_{pname}_mean'] = 0.0
            for suf in ('charged_frac','hydrophobic_frac','aromatic_frac'):
                feats[f'full_{suf}'] = 0.0
        # one-hot WT and mut
        oh_w = onehot_aa(wt); oh_m = onehot_aa(mut)
        for i, a in enumerate(AA1):
            feats[f'wt_oh_{a}'] = float(oh_w[i])
            feats[f'mut_oh_{a}'] = float(oh_m[i])
        # explicit mutation-environment interaction terms
        dh = feats['d_hydro']; dv = feats['d_vol']; dc = feats['d_charge']
        dp = feats['d_polarity']; da = feats['d_arom']
        dhx = feats['d_helix']; dsx = feats['d_sheet']
        b62 = feats['b62']; rsa = feats['rsa']; dens8 = feats['ca_density_8']
        feats['int_dh_contacth'] = dh * feats['contact_hydro_mean']
        feats['int_dh_contactwh'] = dh * feats['contactw_hydro_mean']
        feats['int_dv_contactnorm'] = dv * feats['contact_res_8_norm']
        feats['int_dv_dens8'] = dv * dens8
        feats['int_dc_contactc'] = dc * feats['contact_charge_mean']
        feats['int_dp_contactp'] = dp * feats['contact_polarity_mean']
        feats['int_da_contacta'] = da * feats['contact_arom_mean']
        feats['int_dh_rsa'] = dh * rsa
        feats['int_dv_rsa'] = dv * rsa
        feats['int_dv_buried'] = dv * (1.0 - rsa)
        feats['int_dh_buried'] = dh * (1.0 - rsa)
        feats['int_b62_rsa'] = b62 * rsa
        feats['int_b62_dens8'] = b62 * dens8
        feats['int_b62_buried'] = b62 * (1.0 - rsa)
        feats['int_dh_win5h'] = dh * feats['win5_hydro_mean']
        feats['int_dh_win10h'] = dh * feats['win10_hydro_mean']
        feats['int_dv_win5v'] = dv * feats['win5_vol_mean']
        feats['int_dc_win5c'] = dc * feats['win5_charge_mean']
        feats['int_dh_sshelix'] = dhx * feats['ss_helix']
        feats['int_ds_sssheet'] = dsx * feats['ss_sheet']
        feats['int_dh_win5he'] = dhx * feats['win5_helix_mean']
        feats['int_ds_win5sh'] = dsx * feats['win5_sheet_mean']
        ddg = feats['ddG']; ddgv = 1.0 - feats['ddG_missing']
        feats['int_ddg_rsa'] = ddg * rsa * ddgv
        feats['int_ddg_dens8'] = ddg * dens8 * ddgv
        feats['int_ddg_dh'] = ddg * dh * ddgv
        feats['int_ddg_b62'] = ddg * b62 * ddgv
        feats['int_ddg_dv'] = ddg * dv * ddgv
        feats['int_ddg_contacth'] = ddg * feats['contact_hydro_mean'] * ddgv
        # categorical info stored separately for embeddings/one-hot
        feats['_PDBid'] = pdbid_raw
        feats['_Chain'] = chain
        feats['_RESN'] = resn
        feats['_RESwt'] = wt
        feats['_RESmut'] = mut
        feats['_Protein'] = str(s.get('Protein','')).strip()
        feats['_Organism'] = str(s.get('Organism','')).strip()
        feats['_Tech'] = str(s.get('Exp.Tech.','')).strip()
        feats['_Tmexp'] = parse_num(s.get('Tmexp [wt]', np.nan))
        rows.append(feats)
    fdf = pd.DataFrame(rows)
    return fdf


# ============================================================================
# Target-encoding utilities
# ============================================================================


# normalized amino-acid property vectors for mutation similarity
_AA_VEC = {}
for _a in AA1:
    _AA_VEC[_a] = np.array([
        HYDRO[_a]/4.0,
        VOL[_a]/80.0,
        CHARGE[_a],
        POLARITY[_a]/4.0,
        AROM[_a],
        HELIX[_a],
        SHEET[_a],
        FLEX[_a],
    ], dtype=float)

def _sim_weight(a,b):
    va=_AA_VEC.get(a); vb=_AA_VEC.get(b)
    if va is None or vb is None:
        return 0.0
    d=float(np.sqrt(np.mean((va-vb)**2)))
    return d

def _group_map(keys, y):
    d={}
    for k, v in zip(keys, y):
        if k in d:
            d[k][0]+=v; d[k][1]+=1; d[k][2]+=v*v
        else:
            d[k]=[v,1,v*v]
    return d

def compute_te(query_F, ref_F, ref_y):
    """Compute target-encoding features for query using reference rows (query not in ref)."""
    ref_y=np.asarray(ref_y,dtype=float)
    n_ref=len(ref_y)
    gm=float(ref_y.mean()) if n_ref else 0.0
    out={}
    specs=[
        ('pdb', ['_PDBid'], 3.0, gm),
        ('protein', ['_Protein'], 3.0, gm),
        ('organism', ['_Organism'], 3.0, gm),
        ('tech', ['_Tech'], 3.0, gm),
        ('g_wt', ['_RESwt'], 5.0, gm),
        ('g_mut', ['_RESmut'], 5.0, gm),
        ('g_sub', ['_RESwt','_RESmut'], 3.0, gm),
    ]
    maps={}
    for name, cols, k, prior in specs:
        if len(cols)==1:
            keys=ref_F[cols[0]].values
        else:
            keys=list(zip(*[ref_F[c].values for c in cols]))
        d=_group_map(keys, ref_y)
        maps[name]=d
        qkeys=query_F[cols[0]].values if len(cols)==1 else list(zip(*[query_F[c].values for c in cols]))
        vals=[]; cnts=[]; stds=[]
        for qk in qkeys:
            rec=d.get(qk)
            if rec is None:
                vals.append(prior); cnts.append(0); stds.append(0.0)
            else:
                s,n,ss=rec
                vals.append((s+k*prior)/(n+k)); cnts.append(n)
                stds.append(math.sqrt(max(ss/n-(s/n)**2,0.0)) if n>0 else 0.0)
        out['te_'+name+'_mean']=vals
        out['te_'+name+'_count']=cnts
        if name=='pdb':
            out['te_pdb_std']=stds
    pdb_d=maps['pdb']
    def pdb_parent(pid):
        rec=pdb_d.get(pid)
        if rec is None: return gm, 0
        s,n,ss=rec
        return (s+3.0*gm)/(n+3.0), n
    # PDB target distribution stats (median, quantiles)
    pdb_vals={}
    for pid, yv in zip(ref_F['_PDBid'].values, ref_y):
        pdb_vals.setdefault(pid, []).append(float(yv))
    pmed=[]; pq25=[]; pq75=[]
    for pid in query_F['_PDBid'].values:
        arr=pdb_vals.get(pid)
        if arr:
            a=np.asarray(arr,dtype=float)
            pmed.append(float(np.median(a))); pq25.append(float(np.percentile(a,25))); pq75.append(float(np.percentile(a,75)))
        else:
            pmed.append(gm); pq25.append(gm); pq75.append(gm)
    out['te_pdb_median']=pmed; out['te_pdb_q25']=pq25; out['te_pdb_q75']=pq75
    # hierarchical PDB + position/wt/mut
    for name, cols in [('pdbpos',['_PDBid','_RESN']),('pdbwt',['_PDBid','_RESwt']),('pdbmut',['_PDBid','_RESmut'])]:
        keys=list(zip(*[ref_F[c].values for c in cols]))
        d=_group_map(keys, ref_y)
        qkeys=list(zip(*[query_F[c].values for c in cols]))
        means=[]; cnts=[]; raws=[]; devs=[]
        for pid, qk in zip(query_F['_PDBid'].values, qkeys):
            parent,pn=pdb_parent(pid)
            rec=d.get(qk)
            if rec is None:
                means.append(parent); cnts.append(0); raws.append(parent); devs.append(0.0)
            else:
                s,n,ss=rec; raw=s/n
                k=1.5 if name=='pdbpos' else 2.0
                sm=(s+k*parent)/(n+k)
                means.append(sm); cnts.append(n); raws.append(raw); devs.append(raw-parent)
        out['te_'+name+'_mean']=means
        out['te_'+name+'_raw']=raws
        out['te_'+name+'_dev']=devs
        out['te_'+name+'_count']=cnts
    # similarity-weighted same-position target encoding
    pos_ref={}
    for i in range(len(ref_F)):
        key=(ref_F['_PDBid'].iat[i], int(ref_F['_RESN'].iat[i]))
        pos_ref.setdefault(key, []).append((ref_F['_RESmut'].iat[i], float(ref_y[i])))
    for sigma,k,prefix in [(0.8,2.0,'possim_tight'),(2.0,2.0,'possim_loose')]:
        means=[]; wsums=[]
        for i in range(len(query_F)):
            pid=query_F['_PDBid'].iat[i]; qpos=int(query_F['_RESN'].iat[i]); qmut=query_F['_RESmut'].iat[i]
            parent,pn=pdb_parent(pid)
            rec=pos_ref.get((pid,qpos))
            if not rec:
                means.append(parent); wsums.append(0.0); continue
            sw=0.0; sy=0.0
            for rm,ry in rec:
                d=_sim_weight(qmut,rm)
                w=math.exp(-0.5*(d/sigma)**2)
                sw+=w; sy+=w*ry
            if sw<1e-12:
                means.append(parent); wsums.append(0.0)
            else:
                means.append((sy+k*parent)/(sw+k)); wsums.append(sw)
        out['te_'+prefix+'_mean']=means
        out['te_'+prefix+'_wsum']=wsums
    # by-PDB arrays for window/spatial
    bypdb={}
    for i in range(len(ref_F)):
        pid=ref_F['_PDBid'].iat[i]
        rec=bypdb.get(pid)
        if rec is None:
            rec={'pos':[], 'y':[], 'ca':[]}; bypdb[pid]=rec
        rec['pos'].append(float(ref_F['_RESN'].iat[i]))
        rec['y'].append(float(ref_y[i]))
        rec['ca'].append([ref_F['_ca_x'].iat[i],ref_F['_ca_y'].iat[i],ref_F['_ca_z'].iat[i]])
    for pid in bypdb:
        bypdb[pid]['pos']=np.asarray(bypdb[pid]['pos']); bypdb[pid]['y']=np.asarray(bypdb[pid]['y']); bypdb[pid]['ca']=np.asarray(bypdb[pid]['ca'],dtype=float)
    for sigma,k,prefix in [(1.5,2.0,'posw2'),(3.5,2.0,'posw5'),(7.0,2.0,'posw10')]:
        means=[]; wsums=[]
        for i in range(len(query_F)):
            pid=query_F['_PDBid'].iat[i]; qpos=float(query_F['_RESN'].iat[i])
            parent,pn=pdb_parent(pid); rec=bypdb.get(pid)
            if rec is None:
                means.append(parent); wsums.append(0.0); continue
            dist=np.abs(rec['pos']-qpos)
            w=np.exp(-0.5*(dist/sigma)**2)
            ws=float(w.sum())
            if ws<1e-9:
                means.append(parent); wsums.append(0.0)
            else:
                means.append((float((w*rec['y']).sum())+k*parent)/(ws+k)); wsums.append(ws)
        out['te_'+prefix+'_mean']=means; out['te_'+prefix+'_wsum']=wsums
    for sigma,k,prefix in [(4.0,2.0,'spw6'),(8.0,2.0,'spw12')]:
        means=[]; wsums=[]; means2=[]; wsums2=[]
        for i in range(len(query_F)):
            pid=query_F['_PDBid'].iat[i]
            qca=np.array([query_F['_ca_x'].iat[i],query_F['_ca_y'].iat[i],query_F['_ca_z'].iat[i]],dtype=float)
            qpos=float(query_F['_RESN'].iat[i])
            parent,pn=pdb_parent(pid); rec=bypdb.get(pid)
            if rec is None or np.isnan(qca).any():
                means.append(parent); wsums.append(0.0); means2.append(parent); wsums2.append(0.0); continue
            d=np.linalg.norm(rec['ca']-qca[None,:],axis=1)
            valid=~np.isnan(d)
            if not valid.any():
                means.append(parent); wsums.append(0.0); means2.append(parent); wsums2.append(0.0); continue
            dist=d[valid]; yy=rec['y'][valid]; poses=rec['pos'][valid]
            w=np.exp(-0.5*(dist/sigma)**2); ws=float(w.sum())
            if ws<1e-9:
                means.append(parent); wsums.append(0.0)
            else:
                means.append((float((w*yy).sum())+k*parent)/(ws+k)); wsums.append(ws)
            # excluding exact same sequence position
            w2=w*(poses!=qpos)
            ws2=float(w2.sum())
            if ws2<1e-9:
                means2.append(parent); wsums2.append(0.0)
            else:
                means2.append((float((w2*yy).sum())+k*parent)/(ws2+k)); wsums2.append(ws2)
        out['te_'+prefix+'_mean']=means; out['te_'+prefix+'_wsum']=wsums
        out['te_'+prefix+'_exclpos_mean']=means2; out['te_'+prefix+'_exclpos_wsum']=wsums2
    # PDB training Tm lookup (target-free)
    tm_by_pdb={}
    for i in range(len(ref_F)):
        v=ref_F['_Tmexp'].iat[i]
        if np.isnan(v) or v<=0: continue
        tm_by_pdb.setdefault(ref_F['_PDBid'].iat[i],[]).append(float(v))
    tm_means=[]; tm_cnts=[]; tm_stds=[]
    for pid in query_F['_PDBid'].values:
        vals=tm_by_pdb.get(pid)
        if vals:
            tm_means.append(float(np.mean(vals))); tm_cnts.append(len(vals)); tm_stds.append(float(np.std(vals)) if len(vals)>1 else 0.0)
        else:
            tm_means.append(np.nan); tm_cnts.append(0); tm_stds.append(0.0)
    out['pdb_tm_mean']=tm_means; out['pdb_tm_count']=tm_cnts; out['pdb_tm_std']=tm_stds
    te_df=pd.DataFrame(out, index=query_F.index)
    if te_df['pdb_tm_mean'].notna().any():
        te_df['pdb_tm_mean']=te_df['pdb_tm_mean'].fillna(te_df['pdb_tm_mean'].mean())
    else:
        te_df['pdb_tm_mean']=0.0
    return te_df


# ============================================================================
# Main training / prediction pipeline
# ============================================================================

import glob
import json
import time
import warnings
warnings.filterwarnings('ignore')

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import TensorDataset, DataLoader
from sklearn.model_selection import KFold
from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import RandomForestRegressor, HistGradientBoostingRegressor


class MLP(nn.Module):
    def __init__(self, d, hidden=(256, 128), dropout=0.3):
        super().__init__()
        layers = []
        prev = d
        for h in hidden:
            layers += [nn.Linear(prev, h), nn.BatchNorm1d(h), nn.GELU(), nn.Dropout(dropout)]
            prev = h
        layers.append(nn.Linear(prev, 1))
        self.net = nn.Sequential(*layers)

    def forward(self, x):
        return self.net(x).squeeze(-1)


def train_mlp(X_all, y_all, X_test, seed=0, hidden=(256, 128), dropout=0.3,
              wd=1e-2, lr=1e-3, epochs=250, bs=64, patience=40,
              val_frac=0.12, label=''):
    """Train one MLP with a small internal early-stopping split; return test predictions."""
    rng = np.random.RandomState(seed + 10007)
    n = len(X_all)
    idx = np.arange(n)
    rng.shuffle(idx)
    nv = max(1, int(n * val_frac))
    vi = idx[:nv]
    ti = idx[nv:]
    ym = float(y_all[ti].mean())
    ys = float(y_all[ti].std()) + 1e-8
    Xt = X_all[ti]
    yt = ((y_all[ti] - ym) / ys).astype(np.float32)
    Xv = X_all[vi]
    yv = y_all[vi]

    torch.manual_seed(seed)
    np.random.seed(seed)
    model = MLP(Xt.shape[1], hidden=hidden, dropout=dropout)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=wd)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs, eta_min=lr * 0.02)
    dl = DataLoader(
        TensorDataset(torch.tensor(Xt), torch.tensor(yt)),
        batch_size=min(bs, len(Xt)), shuffle=True,
        generator=torch.Generator().manual_seed(seed)
    )
    Xv_t = torch.tensor(Xv)
    best = 1e18
    best_state = None
    best_ep = 0
    bad = 0
    for ep in range(epochs):
        model.train()
        for xb, yb in dl:
            opt.zero_grad()
            pred = model(xb)
            loss = F.mse_loss(pred, yb)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
        sched.step()
        model.eval()
        with torch.no_grad():
            pv = model(Xv_t).numpy() * ys + ym
        rmse = float(np.sqrt(np.mean((yv - pv) ** 2)))
        if rmse < best - 1e-4:
            best = rmse
            best_ep = ep
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
            bad = 0
        else:
            bad += 1
        if bad >= patience:
            break
    model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        pred = model(torch.tensor(X_test)).numpy() * ys + ym
    print(f'  [{label}] seed={seed} best_ep={best_ep} inner_val_rmse={best:.4f}')
    return pred


def find_pucci_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, 'benchmark', 'datasets', 'pucci'),
        os.path.join(os.getcwd(), 'benchmark', 'datasets', 'pucci'),
        os.path.join(here, 'benchmark', 'datasets', 'pucci', 'pucci'),
        os.path.join(os.getcwd(), 'benchmark', 'datasets', 'pucci', 'pucci'),
    ]
    for c in candidates:
        if os.path.exists(os.path.join(c, 'pucci-proteins_train.csv')) and os.path.isdir(os.path.join(c, 'PDBs')):
            return c
    # fallback recursive search under script dir and cwd
    for root in [here, os.getcwd()]:
        for dirpath, dirnames, filenames in os.walk(root):
            if 'pucci-proteins_train.csv' in filenames and 'pucci-proteins_test.csv' in filenames:
                return dirpath
    raise FileNotFoundError('Could not locate PUCCI dataset directory')


def add_ca_features(F, df, base, cache):
    xs = []; ys = []; zs = []
    for i in range(len(df)):
        pid = str(df.iloc[i]['PDBid']).strip().lower()
        path = resolve_pdb_path(base, pid)
        bid = os.path.splitext(os.path.basename(path))[0].lower() if path else pid
        st = cache.get(bid)
        ch = str(df.iloc[i]['Chain']).strip()
        rn = int(df.iloc[i]['RESN'])
        ca = np.full(3, np.nan, dtype=np.float32)
        if st is not None:
            key_ch = ch
            if key_ch not in st.chains:
                if key_ch.upper() in st.chains:
                    key_ch = key_ch.upper()
                elif key_ch.lower() in st.chains:
                    key_ch = key_ch.lower()
            if key_ch in st.chains:
                idx = st.residue_index(key_ch, rn)
                if idx is not None:
                    ca = st.chains[key_ch][idx]['ca']
        xs.append(float(ca[0])); ys.append(float(ca[1])); zs.append(float(ca[2]))
    F = F.copy()
    F['_ca_x'] = xs; F['_ca_y'] = ys; F['_ca_z'] = zs
    return F


def make_oof_te(F, y, n_splits=10, seed=42):
    kf = KFold(n_splits=n_splits, shuffle=True, random_state=seed)
    parts = []
    for a, b in kf.split(F):
        td = compute_te(F.iloc[b].reset_index(drop=True),
                        F.iloc[a].reset_index(drop=True), y[a])
        td.index = F.index[b]
        parts.append(td)
    return pd.concat(parts).sort_index()


def combine_features(Fq, TE, feat_cols, med=None):
    X = pd.concat([Fq[feat_cols].reset_index(drop=True), TE.reset_index(drop=True)], axis=1)
    # Physically-motivated derived features from the experimental metadata and
    # the wild-type melting temperature recovered from the reference split.
    tmK = TE['pdb_tm_mean'].values + 273.15
    TK = X['T'].values + 273.15
    dH = X['dH_wt'].values
    ddG = X['ddG'].values
    valid = ((X['ddG_missing'].values == 0) & (X['T_missing'].values == 0) &
             (X['dH_wt_missing'].values == 0) & (np.abs(dH) > 1e-3))
    with np.errstate(divide='ignore', invalid='ignore'):
        est_raw = np.where(valid, ddG * tmK ** 2 / (dH * TK), 0.0)
    X['ddTm_est'] = np.clip(est_raw, -25, 25)
    X['ddTm_est_raw'] = np.clip(est_raw, -100, 100)
    X['ddTm_est_valid'] = valid.astype(float)
    X['ddG_over_dH'] = np.where(valid, ddG / dH, 0.0)
    X['ddG_times_tm'] = np.where(valid, ddG * tmK, 0.0)
    X['ddG_over_Tm'] = np.where(valid, ddG / tmK, 0.0)
    X['TmK'] = tmK
    # interactions of the dominant stability signal with structural context
    X['int2_ddG_rsa'] = X['ddG_over_dH'].values * X['rsa'].values
    X['int2_ddG_dens8'] = X['ddG_over_dH'].values * X['ca_density_8'].values
    X['int2_ddG_dh'] = X['ddG_over_dH'].values * X['d_hydro'].values
    X['int2_ddG_b62'] = X['ddG_over_dH'].values * X['b62'].values
    X['int2_ddG_T'] = X['ddG'].values * X['T'].values
    X = X.replace([np.inf, -np.inf], np.nan)
    if med is None:
        med = X.median(numeric_only=True)
    X = X.fillna(med).fillna(0)
    return X, med


def main():
    t_start = time.time()
    try:
        torch.set_num_threads(min(4, max(1, os.cpu_count() or 1)))
    except Exception:
        pass

    base = find_pucci_dir()
    print('Dataset directory:', base)

    tr = load_split(base, 'train')
    dv = load_split(base, 'dev')
    te = load_split(base, 'test')
    print(f'Loaded splits: train={len(tr)}, dev={len(dv)}, test={len(te)}')

    all_meta = pd.concat([tr.assign(_split='train'), dv.assign(_split='dev'), te.assign(_split='test')],
                         ignore_index=True)
    cache = build_structure_cache(base, all_meta['PDBid'].unique())
    print(f'Parsed {len(cache)} PDB structures')

    Ftr = extract_features(tr, cache, base)
    Fdv = extract_features(dv, cache, base)
    Fte = extract_features(te, cache, base)
    Ftr = add_ca_features(Ftr, tr, base, cache)
    Fdv = add_ca_features(Fdv, dv, base, cache)
    Fte = add_ca_features(Fte, te, base, cache)
    print(f'Feature extraction complete ({Ftr.shape[1]} raw features) in {time.time()-t_start:.1f}s')

    feat_cols = [c for c in Ftr.columns if not c.startswith('_') and Ftr[c].dtype != object]

    # Training data: use both train and dev (dev labels are provided)
    Fall = pd.concat([Ftr, Fdv], ignore_index=True)
    y_all = np.concatenate([tr['ΔTmexp'].values.astype(float),
                            dv['ΔTmexp'].values.astype(float)])
    Fte = Fte.reset_index(drop=True)

    # Out-of-fold target encodings for training rows; full reference for test
    TE_oof = make_oof_te(Fall, y_all, n_splits=10, seed=42)
    TE_test = compute_te(Fte, Fall, y_all)
    X_all, med = combine_features(Fall, TE_oof, feat_cols)
    X_test, _ = combine_features(Fte, TE_test, feat_cols, med=med)
    all_cols = list(X_all.columns)
    print(f'Built design matrices: train={X_all.shape}, test={X_test.shape}')

    # Feature ranking from a random forest trained on the reference data
    rf = RandomForestRegressor(n_estimators=300, max_depth=10, min_samples_leaf=2,
                               max_features=0.3, n_jobs=1, random_state=0)
    rf.fit(X_all.values, y_all)
    imp = pd.Series(rf.feature_importances_, index=all_cols).sort_values(ascending=False)
    print('Top 20 features:', ', '.join(imp.index[:20].tolist()))

    # Ensemble of neural networks trained on complementary top feature subsets
    # (a small subset prevents over-fitting on this dataset; two subset sizes
    # give diversity).
    configs = [
        dict(K=50, hidden=(256, 128), dropout=0.30, n_seeds=7),
        dict(K=80, hidden=(128, 64), dropout=0.25, n_seeds=5),
    ]

    all_preds = []
    nn_preds = []
    for ci, cfg in enumerate(configs):
        K = min(cfg['K'], len(all_cols))
        sel = imp.index[:K].tolist()
        sc = StandardScaler()
        A = sc.fit_transform(X_all[sel].values).astype(np.float32)
        B = sc.transform(X_test[sel].values).astype(np.float32)
        A = np.clip(A, -5, 5)
        B = np.clip(B, -5, 5)
        sub_preds = []
        for seed in range(cfg['n_seeds']):
            p = train_mlp(A, y_all, B, seed=ci * 100 + seed,
                          hidden=cfg['hidden'], dropout=cfg['dropout'],
                          label=f'K={K}')
            sub_preds.append(p)
        sub_mean = np.mean(sub_preds, axis=0)
        nn_preds.append(sub_mean)
        all_preds.append(sub_mean)
        print(f'Finished subset K={K} ({cfg["n_seeds"]} seeds) at {time.time()-t_start:.1f}s')

    # A gradient-boosted tree model on the full feature table is added with a
    # small weight as a robust tabular regularizer to the neural ensemble.
    hgb = HistGradientBoostingRegressor(
        max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
        min_samples_leaf=10, l2_regularization=1.0, random_state=0
    )
    hgb.fit(X_all.values, y_all)
    hgb_pred = hgb.predict(X_test.values)

    nn_pred = np.mean(np.stack(nn_preds, axis=0), axis=0)
    final_pred = 0.55 * nn_pred + 0.45 * hgb_pred
    # guard against unreasonable extrapolation
    final_pred = np.clip(final_pred, -25.0, 25.0)

    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pred_results')
    if not os.path.isdir(out_dir):
        out_dir = os.path.join(os.getcwd(), 'pred_results')
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, 'pucci-proteins_test_pred.csv')
    out_df = pd.DataFrame({'deltaTm': final_pred})
    out_df.to_csv(out_path, index=False)
    print(f'Saved {len(out_df)} predictions to {out_path}')
    print(f'Prediction stats: mean={final_pred.mean():.3f}, std={final_pred.std():.3f}, '
          f'min={final_pred.min():.3f}, max={final_pred.max():.3f}')
    print(f'Total runtime: {time.time()-t_start:.1f}s')


if __name__ == '__main__':
    main()
